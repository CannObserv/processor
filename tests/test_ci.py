"""The CI workflow's load-bearing choices (#12), pinned so they cannot drift quietly."""

import hashlib
import os
import re
import shlex
import socket
import subprocess
import warnings
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
WIF_SA = "co-pypi-reader@co-gcs.iam.gserviceaccount.com"
# The broker's exact engine: Valkey 7.2.14 since broker#85 (processor#54). redis-py
# sends CLIENT SETINFO on every connect, and 7.2 is the first engine that has it, so the
# ACL checks it: the broker grants it with the engine, and the suite's user mirrors that.
# valkey/valkey, the image broker#85 names; ci_service.sh picks the registry (#261). A
# 7.0 rollback (broker#85) reverts this pin and the grant together: 7.0 refuses
# +client|setinfo.
BROKER_REDIS = "valkey/valkey:7.2.14"
# The engine's own client: the image's redis-cli is only a compat symlink.
HEALTH_CMD = "valkey-cli ping"
# Starts a job's service container, from a second registry when the first refuses the
# pull (#261, gregoryfoster/skills#854). A copy of the skill's, never edited here.
SERVICE = REPO / "scripts" / "ci_service.sh"
VENDORED = "skills-vendor/*/skills/init-project-fastapi/assets"
# Docker Hub's names. GitHub's shared runners exhaust its anonymous pull limit: on
# 2026-10-09 the redis service failed to pull twice, and since #34 a red main run blocks
# scripts/deploy.sh (#43).
DOCKER_HUB = {
    "docker.io",
    "index.docker.io",
    "registry-1.docker.io",
    "registry.hub.docker.com",
}
AUDIT_WORKFLOW = WORKFLOW.parent / "audit.yml"
# co-processor's image: every job runs on it, not ubuntu-latest (#81, as broker#88).
NODE = "co-processor"
NODE_IMAGE = "ubuntu-24.04"
OS_RELEASE = Path("/etc/os-release")
# Each action's floor major: what #80 pinned (broker's majors, operator 2026-10-29).
# A floor, not an exact major, so a Dependabot major PR passes and a downgrade fails.
# Below them lie Node 20 majors: setup-uv@v5 and auth@v2 target Node 20, which GitHub
# deprecated (run 36962791709 warned it was forcing them onto Node 24).
ACTIONS = {
    "actions/checkout": 7,
    "astral-sh/setup-uv": 10,
    "google-github-actions/auth": 3,
}
# § CI pins and Dependabot's table: each action `ci.yml` pins, by its full version.
PIN_DOC = REPO / "docs" / "DEPENDENCIES.md"
PIN_ROW = re.compile(r"^\| `([\w.-]+/[\w./-]+)` \| (v\d+\.\d+\.\d+) \|$", re.MULTILINE)
PIN_VERSION = re.compile(r"^[ \t]+(?:- )?uses: ([^@\s]+)@\S+ # (v\d+\.\d+\.\d+)$", re.MULTILINE)
# YAML drops comments, so the pin's `# vX.Y.Z` is read from the text.
PIN = re.compile(r"^[ \t]+(?:- )?uses: ([^@\s]+)@\S+ # v(\d+)\.\d+\.\d+$", re.MULTILINE)
# A `uses:` key, not the word in a comment.
USES_KEY = re.compile(r"^[ \t]+(?:- )?uses:", re.MULTILINE)


@pytest.fixture(scope="module")
def ci() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _steps(job: dict) -> list[dict]:
    return job["steps"]


def _runs(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in _steps(job))


def test_runs_on_pushes_and_prs_to_main(ci: dict) -> None:
    on = ci[True]  # YAML 1.1 reads the bare key `on` as a boolean
    assert on["push"]["branches"] == ["main"]
    assert on["pull_request"]["branches"] == ["main"]


def test_cloud_access_is_job_scoped(ci: dict) -> None:
    """A job's ``permissions`` replace the workflow's, so ``statuses: read`` sits on
    ``test``, whose attest step reads the combined status (#147); at workflow level
    it would be ignored."""
    assert ci["permissions"] == {"contents": "read"}
    cloud = {"contents": "read", "id-token": "write"}
    assert {name: job["permissions"] for name, job in ci["jobs"].items()} == {
        "lint": cloud,
        "test": {**cloud, "statuses": "read"},
    }


PAIR = {
    "UV_INDEX_CO_PYPI_USERNAME": "oauth2accesstoken",
    "UV_INDEX_CO_PYPI_PASSWORD": "${{ steps.auth.outputs.access_token }}",
}


@pytest.mark.parametrize("name", ["lint", "test"])
def test_co_core_comes_keyless_from_the_read_only_identity(ci: dict, name: str) -> None:
    """#121: the WIF step mints an access token for co-pypi-reader, the index's
    reader; the action masks the output."""
    job = ci["jobs"][name]
    (auth,) = [s for s in _steps(job) if s.get("uses", "").startswith("google-github-actions/auth")]
    assert auth["id"] == "auth"
    assert auth["with"]["service_account"] == WIF_SA
    assert auth["with"]["workload_identity_provider"] == "${{ vars.GCP_WIF_PROVIDER }}"
    assert auth["with"]["token_format"] == "access_token"
    steps = _steps(job)
    assert steps.index(auth) < steps.index(_sync_step(job))


def _sync_step(job: dict) -> dict:
    (step,) = [s for s in _steps(job) if s.get("run", "").startswith("uv sync")]
    return step


@pytest.mark.parametrize("name", ["lint", "test"])
def test_only_the_sync_gets_the_token(ci: dict, name: str) -> None:
    """The one step that downloads co-core takes the pair; every later `uv run`
    finds the venv synced. `uv lock --locked` resolves from the lock alone
    (measured offline from an empty cache, #121), so it needs none."""
    job = ci["jobs"][name]
    assert _sync_step(job)["env"] == PAIR
    others = [s for s in _steps(job) if s is not _sync_step(job)]
    assert not [s for s in others if "UV_INDEX" in str(s)]
    assert "UV_INDEX" not in str(ci.get("env", {})) + str(job.get("env", {}))


def test_no_wheelhouse_step_is_left(ci: dict) -> None:
    assert "wheelhouse" not in WORKFLOW.read_text().lower()


@pytest.mark.parametrize("name", ["lint", "test"])
def test_checkout_brings_the_skill_submodules(ci: dict, name: str) -> None:
    (checkout,) = [
        s for s in _steps(ci["jobs"][name]) if s.get("uses", "").startswith("actions/checkout")
    ]
    assert checkout["with"]["submodules"] is True


@pytest.mark.parametrize("workflow", ["ci.yml", "audit.yml", "context-cadence.yml"])
def test_actions_are_at_or_above_their_floor(workflow: str) -> None:
    """The form itself (`@<sha> # vX.Y.Z` on every `uses:`) is test_dependabot.py's."""
    text = (WORKFLOW.parent / workflow).read_text()
    pins = PIN.findall(text)
    assert len(pins) == len(USES_KEY.findall(text)), "a `uses:` without its tag comment"
    for action, major in pins:
        assert action in ACTIONS, f"{action}: an action with no floor here"
        assert int(major) >= ACTIONS[action], f"{action} v{major} < v{ACTIONS[action]}"


def test_the_pin_table_matches_ci() -> None:
    """A mismatch fails here and in the ship gate, and only warns in CI. ``test`` is a
    required check, and nobody pushes to a Dependabot branch, so a failure there would
    keep every bump from merging. The next ship then can't go out until the row moves.
    ``audit.yml``'s pins are ``ci.yml``'s (tests/test_lock_audit.py)."""
    pins = set(PIN_VERSION.findall(WORKFLOW.read_text()))
    assert pins, "found no pin in ci.yml: the pattern broke"
    rows = set(PIN_ROW.findall(PIN_DOC.read_text()))
    if rows == pins:
        return
    message = (
        f"{PIN_DOC.name}'s pin table doesn't match ci.yml: "
        f"the table alone has {sorted(rows - pins)}, ci.yml alone {sorted(pins - rows)}"
    )
    if not os.environ.get("CI"):
        pytest.fail(message)
    warnings.warn(message, stacklevel=1)


@pytest.mark.parametrize("edit", [
    lambda table: re.sub(r"(setup-uv` \| v)\d+", r"\g<1>1", table),  # a stale row
    lambda table: re.sub(r"(?m)^\| `astral-sh/setup-uv`.*\n", "", table),  # a missing one
    lambda table: table + "\n| `someone/else` | v1.0.0 |\n",  # one ci.yml doesn't use
], ids=["stale", "missing", "extra"])  # fmt: skip
def test_a_stale_pin_table_fails_locally_and_warns_in_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, edit
) -> None:
    stale = tmp_path / PIN_DOC.name
    stale.write_text(edit(PIN_DOC.read_text()))
    monkeypatch.setattr(f"{__name__}.PIN_DOC", stale)
    monkeypatch.delenv("CI", raising=False)
    assert isinstance(_outcome_of(test_the_pin_table_matches_ci), pytest.fail.Exception)
    monkeypatch.setenv("CI", "true")
    with pytest.warns(UserWarning, match="pin table doesn't match"):
        test_the_pin_table_matches_ci()


def test_the_uses_count_skips_comments() -> None:
    text = "      # uses: is mentioned here\n      - uses: a/b@c # v1.0.0\n        uses: d/e@f\n"
    assert len(USES_KEY.findall(text)) == 2
    assert PIN.findall(text) == [("a/b", "1")]


@pytest.mark.parametrize("name", ["lint", "test"])
def test_ci_prunes_the_cache_it_saves(ci: dict, name: str) -> None:
    """The repo is public, and a fork's PR can restore a cache saved on `main`.
    Unpruned, that cache holds co-core from the private co-pypi index (#121).
    setup-uv v9 flipped `prune-cache` to false, so it is set, not defaulted (#80,
    as broker#88)."""
    (setup,) = [
        s for s in _steps(ci["jobs"][name]) if s.get("uses", "").startswith("astral-sh/setup-uv")
    ]
    assert setup["with"]["enable-cache"] is True
    assert setup["with"]["prune-cache"] is True


@pytest.mark.parametrize("name", ["lint", "test"])
def test_jobs_are_time_bounded(ci: dict, name: str) -> None:
    # The integration suite blocks on Redis reads: a hang must not bill GitHub's 360.
    assert 0 < ci["jobs"][name]["timeout-minutes"] <= 15


def _runners() -> dict[str, str]:
    """Each job's runs-on, by workflow and job, across ci.yml and audit.yml."""
    return {
        f"{path.name}:{name}": job["runs-on"]
        for path in (WORKFLOW, AUDIT_WORKFLOW)
        for name, job in yaml.safe_load(path.read_text())["jobs"].items()
    }


def test_every_job_runs_on_the_nodes_image() -> None:
    """Not ubuntu-latest, which moved to 26.04 under us (#81, as broker#88): the
    shell lint and the suite run on co-processor's userland."""
    runners = _runners()
    assert {"ci.yml:lint", "ci.yml:test", "audit.yml:audit"} <= set(runners)
    assert set(runners.values()) == {NODE_IMAGE}, runners


def _os_version_id(os_release: Path) -> str:
    found = re.search(r'^VERSION_ID="?([^"\n]+)"?$', os_release.read_text(), re.MULTILINE)
    assert found, f"{os_release} names no VERSION_ID"
    return found[1]


def test_the_node_is_on_that_image() -> None:
    """On co-processor, by hostname (never by the file, broker#79): a node
    upgrade moves NODE_IMAGE and every runs-on with it."""
    if socket.gethostname() != NODE:
        pytest.skip("not co-processor")
    assert f"ubuntu-{_os_version_id(OS_RELEASE)}" == NODE_IMAGE


def _outcome_of(test) -> BaseException | None:
    """The skip, fail or assertion ``test()`` ends in, or ``None`` if it returns.
    A skip is caught too, so "fails on the node" regressing to "skips" shows."""
    try:
        test()
    except (pytest.skip.Exception, pytest.fail.Exception, AssertionError) as outcome:
        return outcome
    return None


@pytest.mark.parametrize(("host", "version_id", "outcome"), [
    ("co-processor", "26.04", AssertionError),
    ("co-processor", "24.04", type(None)),
    ("elsewhere", "26.04", pytest.skip.Exception),
])  # fmt: skip
def test_the_node_check_fails_on_a_node_that_moved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, host: str, version_id: str, outcome: type
) -> None:
    os_release = tmp_path / "os-release"
    os_release.write_text(f'NAME="Ubuntu"\nVERSION_ID="{version_id}"\n')
    monkeypatch.setattr(f"{__name__}.OS_RELEASE", os_release)
    monkeypatch.setattr(socket, "gethostname", lambda: host)
    assert isinstance(_outcome_of(test_the_node_is_on_that_image), outcome)


def test_lint_gates(ci: dict) -> None:
    runs = _runs(ci["jobs"]["lint"])
    for gate in ("uv run ruff check .", "uv run ruff format --check .", "uv lock --locked"):
        assert gate in runs


def test_the_whole_suite_runs_against_the_brokers_redis(ci: dict) -> None:
    job = ci["jobs"]["test"]
    words = shlex.split(_engine_step(job)["run"])
    assert words[:2] == ["bash", "$GITHUB_WORKSPACE/scripts/ci_service.sh"]
    assert dict(zip(words[2::2], words[3::2], strict=True)) == {
        "--image": BROKER_REDIS,
        "--name": "redis",
        "--publish": "6379:6379",
        "--health-cmd": HEALTH_CMD,
    }
    runs = [line for line in _runs(job).splitlines() if "pytest" in line]
    assert runs == [FULL_SUITE, INTEGRATION], "a marker filter would drop the integration tests"


def _engine_step(job: dict) -> dict:
    (step,) = [s for s in _steps(job) if SERVICE.name in s.get("run", "")]
    return step


def test_no_job_takes_a_service_from_one_registry(ci: dict) -> None:
    """``services:`` takes one image: when its registry refuses the pull, the job fails
    before any step, and the commit has no verdict for deploy.sh (#261)."""
    assert [name for name, job in ci["jobs"].items() if "services" in job] == []


def test_the_engine_starts_before_either_suite_whatever_the_trigger(ci: dict) -> None:
    """One of the two pytest steps always runs, and both need the bus: no ``if:``."""
    job = ci["jobs"]["test"]
    engine = _engine_step(job)
    assert "if" not in engine and "continue-on-error" not in engine
    steps = _steps(job)
    for command in (FULL_SUITE, INTEGRATION):
        assert steps.index(engine) < steps.index(_step_running(job, command))


def test_a_job_that_doesnt_pass_prints_the_engines_log(ci: dict) -> None:
    """``services:`` printed it when the job ended; a step's container doesn't. Not
    ``failure()``: GitHub cancels a job that reaches ``timeout-minutes``, and
    ``failure()`` is false in a cancelled one, so a job stuck on the engine said nothing
    (#278). Only once the engine came up: ci_service.sh prints the log of one that
    didn't."""
    job = ci["jobs"]["test"]
    last = _steps(job)[-1]
    assert last["run"] == "docker logs redis"
    assert last["if"] == "${{ !success() && steps.redis.outcome == 'success' }}"
    assert _engine_step(job)["id"] == "redis"


# The local-gate attestation (#147; shipping-work's references/attestation.md).
# CannObserv/status's shape: the attest step reads only on a PR, and the full suite
# skips at step level, so `test` stays `success` and every push to main runs it all:
# deploy.sh's gate is unchanged. The local gate deselects the integration tier, so an
# attested PR still runs that, on the inverse condition.
FULL_SUITE = "uv run pytest"
INTEGRATION = "uv run pytest -m integration"
GITHUB_REPO = "CannObserv/processor"


def _step_running(job: dict, command: str) -> dict:
    (step,) = [s for s in _steps(job) if s.get("run", "").strip() == command]
    return step


def _attest(ci: dict) -> dict:
    (step,) = [s for s in _steps(ci["jobs"]["test"]) if s.get("id") == "attest"]
    return step


def test_the_attest_step_reads_the_heads_combined_status_on_a_pr_only(ci: dict) -> None:
    """Only on a PR. A commit fast-forwarded onto main before #184 is its PR's head,
    which carries ``gate/local``: a read on main's push run would skip the full suite
    on the run deploy.sh reads. Since #184 main's tip is an ungated merge commit. The
    combined status keeps each context's latest state; a page is 30 contexts unless
    asked for more."""
    step = _attest(ci)
    assert step["if"] == "github.event_name == 'pull_request'"
    assert step["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "HEAD": "${{ github.event.pull_request.head.sha || github.sha }}",
    }
    run = step["run"]
    assert "commits/$HEAD/status?per_page=100" in run
    assert '.context == "gate/local" and .state == "success"' in run
    assert '"attested=$(' in run and '"$GITHUB_OUTPUT"' in run


def test_the_attest_step_comes_between_the_sync_and_the_suite(ci: dict) -> None:
    job = ci["jobs"]["test"]
    steps = _steps(job)
    order = [_sync_step(job), _attest(ci), _step_running(job, FULL_SUITE)]
    assert [steps.index(s) for s in order] == sorted(steps.index(s) for s in order)
    assert steps.index(_step_running(job, INTEGRATION)) > steps.index(_attest(ci))


# A minimal evaluator for GitHub's expression syntax: enough for these `if:`s.
# Literals, dotted context paths (missing ones are null, read as ''), ==, !=, !(…),
# &&, ||, parentheses and startsWith. GitHub compares strings case-insensitively; the
# values below are written in one case, so plain equality agrees. A step's implicit
# `success() &&` is not modelled: every earlier step is taken to have passed.
_TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>\|\||&&|==|!=|!|\(|\)|,)|(?P<name>[A-Za-z_][\w.-]*))"
)
_PY = {
    "||": " or ",
    "&&": " and ",
    "!": " not ",
    "==": "==",
    "!=": "!=",
    "(": "(",
    ")": ")",
    ",": ",",
}
_LITERALS = {"true": "True", "false": "False", "null": "''"}


def _value(expression: str, context: dict) -> object:
    """An expression's value: ``a || b`` is the first truthy operand, as on Actions."""

    def lookup(path: str) -> object:
        value: object = context
        for key in path.split("."):
            value = value.get(key, "") if isinstance(value, dict) else ""
        return value

    def starts_with(text: object, prefix: object) -> bool:
        return str(text).lower().startswith(str(prefix).lower())

    out, pos, text = [], 0, expression.strip()
    while pos < len(text):
        found = _TOKEN.match(text, pos)
        assert found and found.end() > pos, f"cannot read {text[pos:]!r}"
        pos = found.end()
        if found["str"] is not None:
            out.append(repr(found["str"][1:-1].replace("''", "'")))
        elif found["op"] is not None:
            # Python's `not` binds looser than `==`, GitHub's `!` tighter: they agree
            # only on a parenthesised operand.
            bare = found["op"] == "!" and not text[pos:].lstrip().startswith("(")
            assert not bare, f"`!` is read only before `(`: {text!r}"
            out.append(_PY[found["op"]])
        elif found["name"] in _LITERALS:
            out.append(_LITERALS[found["name"]])
        elif found["name"] == "startsWith":
            out.append("_starts_with")
        else:
            out.append(f"_lookup({found['name']!r})")
    names = {"__builtins__": {}, "_lookup": lookup, "_starts_with": starts_with}
    return eval("".join(out), names)  # noqa: S307 - our own workflow's text


def _evaluate(expression: str, context: dict) -> bool:
    return bool(_value(expression, context))


# One `${{ … }}`: a whole value is the expression's value, else each is interpolated.
_EXPRESSION = re.compile(r"\$\{\{((?:(?!\}\}).)*)\}\}")


def _resolve(text: str, context: dict) -> object:
    whole = _EXPRESSION.fullmatch(text.strip())
    if whole:
        return _value(whole[1], context)
    return _EXPRESSION.sub(lambda m: str(_value(m[1], context)), text)


@pytest.mark.parametrize(("expression", "expected"), [
    ("github.event_name == 'push'", True),
    ("github.event_name != 'push' || startsWith(github.ref, 'refs/tags/')", False),
    ("!(github.event_name == 'push') || steps.none.outputs.x != 'yes'", True),
    ("github.event.pull_request.user.type == 'Bot'", False),
    ("'it''s' == 'it''s' && true", True),
])  # fmt: skip
def test_the_evaluator_reads_githubs_syntax(expression: str, expected: bool) -> None:
    # Guard the guard: a missing path reads as null, never as an error.
    context = {"github": {"event_name": "push", "ref": "refs/heads/main"}, "steps": {}}
    assert _evaluate(expression, context) is expected


def test_the_evaluator_refuses_a_bare_not() -> None:
    """GitHub's ``!`` binds tighter than ``==``; Python's ``not`` looser. Only ``!(`` is
    read, so ``!a == b`` is refused rather than misread."""
    with pytest.raises(AssertionError, match="only before"):
        _evaluate("!github.event_name == 'push'", {"github": {"event_name": "push"}})


def test_the_resolver_interpolates_and_keeps_a_whole_values_type() -> None:
    context = {"github": {"workflow": "CI", "sha": "abc", "event_name": "push"}}
    assert _resolve("${{ github.workflow }}-${{ github.head_ref || github.sha }}", context) == (
        "CI-abc"
    )
    assert _resolve("${{ github.event_name == 'push' }}", context) is True


@pytest.mark.parametrize("literal", [True, False])
def test_a_literal_cancel_in_progress_reads_as_itself(tmp_path: Path, literal: bool) -> None:
    """A YAML boolean is no expression: `false` must not read as the truthy 'False' (CR 1)."""
    workflow = tmp_path / "w.yml"
    workflow.write_text(
        yaml.safe_dump({"name": "W", "concurrency": {"group": "g", "cancel-in-progress": literal}})
    )
    assert _concurrency(workflow, "push", "a" * 40)[1] is literal


# Every workflow a push to main runs, with each trigger it has but a PR's, read from its
# `on:` (#206), so a trigger added later is held too. A push, a dispatch and a schedule
# all take `github.sha`: head_ref is a PR's alone.
GROUPED = ("ci.yml", "audit.yml")
PR_EVENTS = {"pull_request", "pull_request_target"}


def _main_events(workflow: str) -> list[str]:
    triggers = yaml.safe_load((WORKFLOW.parent / workflow).read_text())[True]  # `on:`
    return [event for event in triggers if event not in PR_EVENTS]


CONCURRENT = pytest.mark.parametrize(
    ("workflow", "event"), [(w, e) for w in GROUPED for e in _main_events(w)]
)


def test_the_cases_cover_each_workflows_main_triggers() -> None:
    """Guard the guard: what `on:` lists today, so an empty read cannot pass quietly."""
    assert _main_events("ci.yml") == ["push", "workflow_dispatch"]
    assert _main_events("audit.yml") == ["push", "schedule", "workflow_dispatch"]


def _concurrency(
    workflow: str | Path, event: str, sha: str, head_ref: str = ""
) -> tuple[str, bool]:
    """The group and cancel-in-progress one run of ``workflow`` gets."""
    spec = yaml.safe_load((WORKFLOW.parent / workflow).read_text())
    github = {"workflow": spec["name"], "event_name": event, "sha": sha}
    github["ref"] = "refs/pull/1/merge" if head_ref else "refs/heads/main"
    if head_ref:
        github["head_ref"] = head_ref
    context = {"github": github}
    group = _resolve(spec["concurrency"]["group"], context)
    cancel = spec["concurrency"]["cancel-in-progress"]
    if isinstance(cancel, str):  # an expression; a YAML boolean is already the value
        cancel = _resolve(cancel, context)
    return str(group), bool(cancel)


@CONCURRENT
def test_each_commit_on_main_has_a_group_of_its_own(workflow: str, event: str) -> None:
    """GitHub keeps one pending run per group, whatever cancel-in-progress says: two
    commits pushed while a run is in progress would cancel the first one's pending run,
    which scripts/deploy.sh then refuses as `cancelled` (#34 CR 1, reversed by #206)."""
    first, cancels = _concurrency(workflow, event, "a" * 40)
    second, _ = _concurrency(workflow, event, "b" * 40)
    assert first != second
    assert not cancels, "a run on main is never cancelled for a newer one"


@pytest.mark.parametrize("workflow", GROUPED)
def test_a_prs_runs_share_a_group_and_cancel_the_superseded(workflow: str) -> None:
    first, cancels = _concurrency(workflow, "pull_request", "a" * 40, head_ref="206-x")
    second, _ = _concurrency(workflow, "pull_request", "b" * 40, head_ref="206-x")
    assert first == second
    assert cancels


@CONCURRENT
def test_a_pr_never_shares_a_group_with_main(workflow: str, event: str) -> None:
    """A PR's group is named for its branch, main's for a commit: they never meet, even
    at one commit."""
    pr, _ = _concurrency(workflow, "pull_request", "a" * 40, head_ref="206-x")
    main, _ = _concurrency(workflow, event, "a" * 40)
    assert pr != main


def _job_run(
    ci: dict,
    event: str,
    *,
    status: bool,
    ref: str = "refs/heads/main",
    bot: bool = False,
    fork: bool = False,
) -> tuple[bool, bool]:
    """Whether the full suite and the integration step run, for one trigger.

    ``status`` is whether the head carries ``gate/local`` = ``success``. The attest
    step's output exists only if that step ran, as on Actions."""
    github: dict = {"event_name": event, "ref": ref, "repository": GITHUB_REPO}
    if event == "pull_request":
        github["event"] = {
            "pull_request": {
                "user": {"type": "Bot" if bot else "User"},
                "head": {"repo": {"full_name": "someone/processor" if fork else GITHUB_REPO}},
            }
        }
    context = {"github": github, "steps": {}}
    if _evaluate(_attest(ci)["if"], context):
        attested = "yes" if status else "no"
        context["steps"] = {"attest": {"outputs": {"attested": attested}}}
    job = ci["jobs"]["test"]
    return tuple(
        _evaluate(_step_running(job, command).get("if", "true"), context)
        for command in (FULL_SUITE, INTEGRATION)
    )


# A tag push never fires ci.yml today (push.branches is [main]). Its rows hold the
# reference's tag clause, should a tag trigger ever be added.
TRIGGERS = pytest.mark.parametrize(("event", "ref", "bot", "fork"), [
    ("push", "refs/heads/main", False, False),
    ("push", "refs/tags/v1.0.0", False, False),
    ("workflow_dispatch", "refs/heads/main", False, False),
    ("pull_request", "refs/pull/1/merge", False, False),
    ("pull_request", "refs/pull/1/merge", True, False),
    ("pull_request", "refs/pull/1/merge", False, True),
])  # fmt: skip


@TRIGGERS
@pytest.mark.parametrize("status", [True, False])
def test_exactly_one_of_the_suite_and_the_integration_tier_runs(
    ci: dict, event: str, ref: str, bot: bool, fork: bool, status: bool
) -> None:
    full, integration = _job_run(ci, event, status=status, ref=ref, bot=bot, fork=fork)
    assert full != integration


@TRIGGERS
def test_the_full_suite_runs_on_every_unattested_trigger(
    ci: dict, event: str, ref: str, bot: bool, fork: bool
) -> None:
    assert _job_run(ci, event, status=False, ref=ref, bot=bot, fork=fork) == (True, False)


@pytest.mark.parametrize(("event", "ref", "bot", "fork"), [
    ("push", "refs/heads/main", False, False),  # main's run, which deploy.sh reads
    ("push", "refs/tags/v1.0.0", False, False),  # unreachable today: see TRIGGERS
    ("workflow_dispatch", "refs/heads/main", False, False),
    ("pull_request", "refs/pull/1/merge", True, False),  # Dependabot
    ("pull_request", "refs/pull/1/merge", False, True),  # a fork
])  # fmt: skip
def test_a_status_never_skips_the_suite_outside_a_humans_pr(
    ci: dict, event: str, ref: str, bot: bool, fork: bool
) -> None:
    """A bot's PR and a fork's never came from a local gate; a push to main reads no
    status at all, so its run is always the whole suite."""
    assert _job_run(ci, event, status=True, ref=ref, bot=bot, fork=fork) == (True, False)


def test_an_attested_humans_pr_runs_only_the_integration_tier(ci: dict) -> None:
    """The local gate ran the rest (pre-ship.sh deselects `integration`)."""
    assert _job_run(ci, "pull_request", status=True) == (False, True)


def test_the_integration_steps_condition_is_the_suites_negated(ci: dict) -> None:
    job = ci["jobs"]["test"]
    full, integration = (_step_running(job, c)["if"] for c in (FULL_SUITE, INTEGRATION))
    assert " ".join(integration.split()) == f"!({' '.join(full.split())})"


def _image(spec: object) -> str | None:
    """The image a ``services.<id>`` or ``container`` value names."""
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        return spec.get("image")
    return None


def _images(workflows: Path = WORKFLOW.parent) -> list[tuple[str, str]]:
    """``(workflow:job[:service|:step n], image)`` for every container image a job pulls."""
    found = []
    for path in sorted(workflows.glob("*.y*ml")):
        jobs = yaml.safe_load(path.read_text()).get("jobs", {})
        for name, job in jobs.items():
            if (image := _image(job.get("container"))) is not None:
                found.append((f"{path.name}:{name}", image))
            for service, spec in (job.get("services") or {}).items():
                if (image := _image(spec)) is not None:
                    found.append((f"{path.name}:{name}:{service}", image))
            for n, step in enumerate(job.get("steps") or [], start=1):
                if (uses := step.get("uses", "")).startswith("docker://"):
                    found.append((f"{path.name}:{name}:step {n}", uses.removeprefix("docker://")))
    return found


def _asked_images(workflows: Path = WORKFLOW.parent) -> list[tuple[str, str]]:
    """``(workflow:job:step n, image)`` for every ``--image`` a step gives ci_service.sh.

    An expression reads as ``$EXPR``, which the script takes in a tag only. A step that
    names the script and no image reads as ``""``, which the script refuses. An image in a
    step's own ``docker run`` or ``docker pull`` isn't read."""
    found = []
    for path in sorted(workflows.glob("*.y*ml")):
        for name, job in yaml.safe_load(path.read_text()).get("jobs", {}).items():
            for n, step in enumerate(job.get("steps") or [], start=1):
                run = str(step.get("run", ""))
                if SERVICE.name not in run:
                    continue
                run = re.sub(r"\$\{\{.*?\}\}", "$EXPR", run).replace("\\\n", " ")
                words = shlex.split(run, comments=True)
                images = [b for a, b in zip(words, words[1:], strict=False) if a == "--image"]
                found += [(f"{path.name}:{name}:step {n}", image) for image in images or [""]]
    return found


def _registry(image: str) -> str:
    """Where an image is pulled from, by Docker's reference grammar: the first component
    names a registry only with a ``.``, ``:`` or capital in it, or as ``localhost``."""
    first, slash, _ = image.partition("/")
    named = "." in first or ":" in first or first != first.lower()
    return first if slash and (named or first == "localhost") else "docker.io"


def _unreadable(image: str) -> bool:
    """An expression where the registry is named: the file doesn't say where it pulls
    from. One past the first ``/`` leaves the registry readable."""
    return "${{" in image.partition("/")[0]


def _from_docker_hub(image: str) -> bool:
    return _unreadable(image) or _registry(image) in DOCKER_HUB


def _hub_pulls(workflows: Path = WORKFLOW.parent, service: Path = SERVICE) -> list[str]:
    """What the workflows would pull from Docker Hub, and what ``service`` refuses to
    pull. The script itself says what it would pull, so an edit to its registries is
    read too."""
    pulled, bad = _images(workflows), []
    for site, image in _asked_images(workflows):
        asked = subprocess.run(
            ["bash", str(service), "--refs", image], capture_output=True, text=True, timeout=30
        )
        pulled += [(site, ref) for ref in asked.stdout.split()]
        if asked.returncode != 0:
            bad.append(f"{site}: {asked.stderr.strip()}")
    return bad + [f"{site}: {image}" for site, image in pulled if _from_docker_hub(image)]


def test_the_image_sweep_finds_docker_step_images(tmp_path: Path) -> None:
    # `uses: docker://<image>` runs a step in a container: a pull like a service's.
    (tmp_path / "x.yml").write_text(
        "jobs:\n  j:\n    steps:\n      - uses: actions/checkout@v5\n"
        "      - uses: docker://redis:7\n"
    )
    assert _images(tmp_path) == [("x.yml:j:step 2", "redis:7")]


def test_the_image_sweep_finds_the_brokers_engine() -> None:
    # Guard the guard: a sweep that finds nothing passes vacuously.
    assert BROKER_REDIS in {image for _, image in _asked_images()}


def test_no_image_is_pulled_from_docker_hub() -> None:
    """An image named without a registry is an anonymous Docker Hub pull (#43)."""
    assert _hub_pulls() == [], (
        "pulled from Docker Hub, or refused by ci_service.sh: start a service with "
        "scripts/ci_service.sh, and take any other image from mirror.gcr.io or public.ecr.aws"
    )


SERVICE_STEP = "steps: [{run: bash scripts/ci_service.sh --name x --image %s}]"


@pytest.mark.parametrize(("job", "clean"), [
    ("container: redis:7", False),
    ("container: {image: docker.io/library/redis:7}", False),
    ("services: {redis: {image: valkey/valkey:7.2.14}}", False),
    ("services: {redis: {image: '${{ vars.IMAGE }}'}}", False),
    ("steps: [{uses: 'docker://redis:7'}]", False),
    ("services: {redis: {image: mirror.gcr.io/valkey/valkey:7.2.14}}", True),
    ("services: {redis: {image: public.ecr.aws/valkey/valkey:7.2.14}}", True),
    (SERVICE_STEP % "valkey/valkey:7.2.14", True),
    (SERVICE_STEP % "docker.io/valkey/valkey:7.2.14", False),
    (SERVICE_STEP % "someone/else:1", False),
    ("steps: [{run: bash scripts/ci_service.sh --name x}]", False),
])  # fmt: skip
def test_the_hub_check_reads_any_workflow(tmp_path: Path, job: str, clean: bool) -> None:
    """Not ci.yml alone, and both registries pass."""
    (tmp_path / "other.yaml").write_text(f"jobs:\n  j:\n    {job}\n")
    assert (_hub_pulls(tmp_path) == []) is clean


def test_the_hub_check_reads_the_scripts_own_registries(tmp_path: Path) -> None:
    # A stub, not an edit of the real one, whose text a newer version may change.
    stub = tmp_path / SERVICE.name
    stub.write_text('echo "docker.io/$2"\n')
    assert [pull.partition(": ")[2] for pull in _hub_pulls(service=stub)] == [
        f"docker.io/{BROKER_REDIS}"
    ]


def _version(text: str, mark: str) -> int:
    """A copied script's version; 0 for one with no marker."""
    found = re.search(rf"(?m)^{mark}: version (\d+)$", text)
    return int(found[1]) if found else 0


SERVICE_MARK = "# init-project-fastapi-ci-service"


def _unedited(text: str) -> bool:
    """Whether the copy still has the sha256 the skill recorded in it, which is taken
    with the recorded digest zeroed."""
    line = re.compile(rf"(?m)^({SERVICE_MARK}-sha256: )(.*)$")
    recorded = line.search(text)
    zeroed = line.sub(rf"\g<1>{'0' * 64}", text)
    return bool(recorded) and recorded[2] == hashlib.sha256(zeroed.encode()).hexdigest()


def test_ci_service_is_the_skills_own_and_current() -> None:
    """Never edited here: the next copy would drop the edit. A lag only warns, so a
    submodule bump's own PR stays green. No vendored copy at all fails, unlike the
    skill's test: this one would otherwise go blind when upstream moves the file."""
    text = SERVICE.read_text()
    assert _unedited(text), (
        f"{SERVICE.name} was edited by hand: restore it from {VENDORED}/{SERVICE.name}, "
        "and raise the change on gregoryfoster/skills"
    )
    vendored = sorted(REPO.glob(f"{VENDORED}/{SERVICE.name}"))
    assert vendored, "skills-vendor/ is not initialised (bash .skills/doctor.sh), or moved it"
    mine = _version(text, SERVICE_MARK)
    for path in vendored:
        theirs = _version(path.read_text(), SERVICE_MARK)
        if theirs > mine:
            warnings.warn(
                f"scripts/{SERVICE.name} is version {mine}, the vendored skill's is version "
                f"{theirs}: cp {path.relative_to(REPO)} scripts/{SERVICE.name}",
                stacklevel=1,
            )


def test_a_hand_edit_of_ci_service_shows() -> None:
    text = SERVICE.read_text()
    assert not _unedited(text + "true\n")
    assert not _unedited(re.sub(rf"(?m)^{SERVICE_MARK}.*\n", "", text)), "its marker removed"
