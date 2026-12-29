"""Processor's deploy hooks, run through the installed core (deploying-releases, #640; #273).

``deploy_harness.py`` beside this is installed, never edited here: it builds a
throwaway origin, checkout, deploy root and host from this repo's tree, with stubs for
systemd, sudo, uv and GitHub, and runs ``scripts/deploy.sh`` there with our hooks. The
core's own behaviour (the CI gate, builds, switching, pruning) is tested upstream, in
gregoryfoster/skills' ``tests/structural/test_deploying_releases_*.py``.

Our ``verify`` asks for what the harness doesn't model, so :func:`harness` puts our own
stubs over four of its commands:

- a restart of ``processor.service`` writes the start records ``processor run`` logs, by
  invocation and pid, and ``journalctl`` filters them by both;
- ``sudo systemd-run`` plays the smoke run;
- ``uv sync`` records where it put the package, editable or not;
- ``sudo bash <installer>`` plays patching-hosts' two installers as root (#272).

The harness leaves submodules out, so :class:`Skills` gives its world one: a skills
repo of our own, pinned by a gitlink as the real one is.

Failures of ours, each given a build: ``FAKE_UNCONTAINED_ON`` (starts with containment
``off``), ``FAKE_NEVER_CONSUMES_ON``, ``FAKE_SMOKE_FAIL_ON``, ``FAKE_SMOKE_UNCONTAINED_ON``.
``FAKE_UV_IGNORES_ENV=1`` is a uv that installs editable whatever it is told.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from processor import drift

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HARNESS = HERE / "deploy_harness.py"
HOOKS = REPO / "scripts" / "deploy_hooks.sh"
CI_WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
MARK_SHA = "# deploying-releases-harness-sha256: "
SERVICE = "processor.service"
DRIFT_UNITS = ("processor-drift.service", "processor-drift.timer")

# Over the harness's own, each kept beside it as harness-<name>.
SUDO = r"""#!/usr/bin/env bash
if [[ "$1 $2" == "-n systemd-run" ]]; then shift; exec "$@"; fi
if [[ "$1 $2" == "-n bash" ]]; then echo "sudo ${*:2}" >>"$FAKE_LOG"; shift; exec "$@"; fi
exec "$FAKE_STUBS/harness-sudo" "$@"
"""

SYSTEMCTL = r"""#!/usr/bin/env bash
state="$FAKE_STATE"
if [[ "$1" == show && " $* " == *" InvocationID "* && "${@: -1}" == processor.service ]]; then
  echo "systemctl $*" >>"$FAKE_LOG"
  pid="$(cat "$state/processor.service.pid")"
  printf 'InvocationID=%s\nMainPID=%s\n' "inv-$pid" "$pid"
  exit 0
fi
"$FAKE_STUBS/harness-systemctl" "$@" || exit
if [[ "$1 $2" == "restart processor.service" &&
  "$(cat "$state/processor.service.active")" == active ]]; then
  pid="$(cat "$state/processor.service.pid")"
  build="$(cat "$FAKE_PROC/$pid/cwd/REVISION" 2>/dev/null || echo dev)"
  mode=required
  [[ "$build" == "${FAKE_UNCONTAINED_ON:-none}" ]] && mode=off
  record() { printf '%s\t%s\t%s\n' "inv-$pid" "$pid" "$1" >>"$state/journal"; }
  record "-- a line that is not JSON --"
  record "{\"message\": \"starting\", \"build\": \"$build\", \"child_containment\": \"$mode\"}"
  [[ "$build" == "${FAKE_NEVER_CONSUMES_ON:-none}" ]] || record '{"message": "consuming"}'
fi
exit 0
"""

JOURNALCTL = r"""#!/usr/bin/env bash
echo "journalctl $*" >>"$FAKE_LOG"
id="" pid=""
for arg in "$@"; do
  case "$arg" in _SYSTEMD_INVOCATION_ID=*) id="${arg#*=}" ;; _PID=*) pid="${arg#*=}" ;; esac
done
while IFS=$'\t' read -r on by record; do
  [[ "${id:-$on}" == "$on" && "${pid:-$by}" == "$by" ]] && printf '%s\n' "$record"
done <"$FAKE_STATE/journal"
exit 0
"""

SYSTEMD_RUN = r"""#!/usr/bin/env bash
echo "systemd-run $*" >>"$FAKE_LOG"
for arg in "$@"; do [[ "$arg" == WorkingDirectory=* ]] && dir="${arg#*=}"; done
build="$(cat "$dir/REVISION")" || exit 200
read -r -t 0.1 line && { echo "smoke: read the core's stdin: $line" >&2; exit 1; }
[[ "$build" == "${FAKE_SMOKE_FAIL_ON:-none}" ]] && { echo "smoke: boom" >&2; exit 1; }
mode=required
[[ "$build" == "${FAKE_SMOKE_UNCONTAINED_ON:-none}" ]] && mode=off
echo '{"message": "consuming"}' >&2
printf '{"result": "pass", "build": "%s", "child_containment": "%s"}\n' "$build" "$mode"
"""

UV = r"""#!/usr/bin/env bash
"$FAKE_STUBS/harness-uv" "$@" || exit
[[ "$1" == sync ]] || exit 0
if [[ "${UV_NO_EDITABLE:-}" == 1 && -z "${FAKE_UV_IGNORES_ENV:-}" ]]; then
  echo "$PWD/.venv/lib/python3.12/site-packages/processor/__init__.py" >.venv/package
else
  echo "$PWD/src/processor/__init__.py" >.venv/package
fi
"""

PYTHON = r"""#!/usr/bin/env bash
if [[ "${@: -1}" == *processor.__file__* ]]; then
  echo "python $PWD $*" >>"$FAKE_LOG"
  exec cat .venv/package
fi
exec "$FAKE_STUBS/harness-fake-python" "$@"
"""


SKILLS = "skills-vendor/gregoryfoster-skills"
SCRIPTS = "skills/patching-hosts/scripts"

# --check as the skill's own gives it: JSON, and 1 when a unit would change.
INSTALLER = r"""#!/usr/bin/env bash
unit="patching-hosts-$(basename "$0" .sh | sed s/install-//).service"
read -r -t 0.1 line && { echo "installer: read stdin: $line" >&2; exit 1; }
[[ -z "${FAKE_CHECK_REFUSES:-}" ]] || { echo "ERROR no line for co-processor" >&2; exit 2; }
if [[ " ${FAKE_UNITS_DIFFER:-} " == *" $unit "* ]]; then
  echo "{\"changed\": [\"$unit\"], \"directives\": {\"$unit\": [\"Service.ExecStart\"]}}"
  exit 1
fi
if [[ " ${FAKE_COMMENTS_DIFFER:-} " == *" $unit "* ]]; then
  echo "{\"changed\": [\"$unit\"], \"directives\": {\"$unit\": []}}"
  exit 1
fi
echo '{"changed": [], "directives": {}}'
"""


class Skills:
    """The world's skills submodule: an origin, and the checkout's copy at the pin."""

    def __init__(self, h) -> None:
        self.h = h
        self.origin = h.tmp / "skills"
        deploy_harness.git(h.tmp, "init", "-q", "-b", "main", str(self.origin))
        self.checkout = h.checkout / SKILLS
        self.pin = self.commit(
            {
                f"{SCRIPTS}/SKILL_COMMIT": "$Format:%H$\n",
                f"{SCRIPTS}/.gitattributes": "SKILL_COMMIT export-subst\n",
                f"{SCRIPTS}/patch-due.sh": "echo one\n",
                f"{SCRIPTS}/report.sh": "echo report\n",
                f"{SCRIPTS}/install-due.sh": INSTALLER,
                f"{SCRIPTS}/install-report.sh": INSTALLER,
                "skills/other/SKILL.md": "never in a release\n",
            }
        )
        self.checkout.parent.mkdir(exist_ok=True)
        if self.checkout.exists():
            self.checkout.rmdir()
        deploy_harness.git(h.tmp, "clone", "-q", str(self.origin), str(self.checkout))
        h.main.append(h._commit(h.checkout, "harness: the skills submodule", push=True))

    def commit(self, files: dict[str, str]) -> str:
        for rel, body in files.items():
            path = self.origin / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        return self.h._commit(self.origin, "skills", push=False)

    def bump(self, files: dict[str, str]) -> str:
        """A new skills commit, pinned by a push to main. The checkout's copy stays
        where it was, as after a ``git pull``."""
        self.pin = self.commit(files)
        self.h.push()  # makes the pusher, at main
        pusher = self.h.tmp / "pusher"
        deploy_harness.git(pusher, "update-index", "--cacheinfo", f"160000,{self.pin},{SKILLS}")
        author = ("-c", "user.email=harness@example.com", "-c", "user.name=harness")
        deploy_harness.git(pusher, *author, "commit", "-q", "-m", "harness: a skills bump")
        deploy_harness.git(pusher, "push", "-q", "origin", "main")
        self.h.main.append(deploy_harness.git(pusher, "rev-parse", "HEAD"))
        return self.pin


def _load():
    """By path, so no package layout under tests/ is assumed."""
    spec = importlib.util.spec_from_file_location("deploy_harness", HARNESS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


deploy_harness = _load()


@pytest.fixture
def harness(tmp_path):
    h = deploy_harness.Harness(REPO, tmp_path)
    for name, body in (
        ("sudo", SUDO),
        ("systemctl", SYSTEMCTL),
        ("journalctl", JOURNALCTL),
        ("uv", UV),
        ("fake-python", PYTHON),
    ):
        h.stub(f"harness-{name}", (h.stubs / name).read_text())
        h.stub(name, body)
    h.stub("systemd-run", SYSTEMD_RUN)
    (h.state / "journal").touch()
    h.skills = Skills(h)
    yield h
    h.cleanup()


def sourced(expression: str, **env: str) -> str:
    """What bash prints after sourcing the hooks file, from an otherwise bare environment."""
    return subprocess.run(
        ["bash", "-c", f'source "$1"; {expression}', "_", str(HOOKS)],
        env={"PATH": "/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def journaled(h) -> list[str]:
    prefix = "logger -t processor-deploy "
    return [c.removeprefix(prefix) for c in h.calls() if c.startswith(prefix)]


def verdict(h, build: str) -> str:
    """What our verify journals (#93): both proofs, and the pid that gave the first."""
    pid = (h.state / f"{SERVICE}.pid").read_text().strip()
    return (
        f"processor runs {build}: pid {pid} logged starting (child_containment required),"
        " then consuming; the smoke run passed"
    )


def deployed(h) -> str:
    """A first deploy, verified: the build to switch back to."""
    result = h.deploy()
    assert result.returncode == 0, result.stdout + result.stderr
    build = h.build(h.main[-1])
    h.reset_log()
    return build


def test_the_harness_is_unedited():
    text = HARNESS.read_text()
    match = re.search(rf"^{re.escape(MARK_SHA)}(\w+)$", text, flags=re.M)
    assert match, "deploy_harness.py has no marker: run install.sh --harness"
    zeroed = text.replace(match.group(0), MARK_SHA + "0" * 64, 1)
    assert hashlib.sha256(zeroed.encode()).hexdigest() == match.group(1), (
        "tests/deploy/deploy_harness.py was edited by hand: raise the change on "
        "gregoryfoster/skills, then install.sh --harness"
    )


class TestTheVerify:
    """``processor.service``: the new process's own start records, then the smoke run."""

    def test_a_deploy_of_main_verifies_and_journals_both_proofs(self, harness):
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        build = harness.build(harness.main[-1])
        assert harness.target("live") == f"releases/{build}"
        said = journaled(harness)
        assert said.index(f"live -> {build} (was nothing)") < said.index(verdict(harness, build))
        assert said.index(verdict(harness, build)) < said.index(f"live is on {build}")

    @pytest.mark.parametrize(
        ("fake", "why"),
        [
            ("FAKE_DIES_ON", "did not log starting"),
            # Production runs required: a release that starts uncontained is not deployed.
            ("FAKE_UNCONTAINED_ON", "did not log starting"),
            ("FAKE_NEVER_CONSUMES_ON", "did not log starting"),
            ("FAKE_SMOKE_FAIL_ON", "smoke: boom"),
            ("FAKE_SMOKE_UNCONTAINED_ON", "the smoke run failed on"),
        ],
    )
    def test_a_build_that_fails_it_switches_back_and_the_old_one_is_proved(
        self, harness, fake, why
    ):
        old = deployed(harness)
        new = harness.build(harness.push())
        result = harness.deploy(**{fake: new})
        assert result.returncode == 1, result.stdout + result.stderr
        assert why in result.stderr and new in result.stderr
        assert harness.target("live") == f"releases/{old}"
        # The switch back runs the same hook: it must prove <want>, never $release,
        # which is the build that just failed.
        said = journaled(harness)
        assert verdict(harness, old) in said
        assert not [line for line in said if line.startswith(f"processor runs {new}")]
        smoked = [c for c in harness.calls() if c.startswith("systemd-run")]
        assert f"WorkingDirectory={harness.root}/releases/{old} " in smoked[-1]
        assert f"{harness.root}/releases/{old}/.venv/bin/python" in smoked[-1]

    def test_when_the_old_build_fails_too_it_exits_4(self, harness):
        deployed(harness)
        harness.push()
        harness.stub("systemd-run", "#!/usr/bin/env bash\nexit 1\n")
        result = harness.deploy()
        assert result.returncode == 4 and "NOT answering" in result.stderr

    def test_another_starts_records_never_count(self, harness):
        """By pid alone, an older process that had the same one could pass the verify
        with its own records (CR 5 of #2). The invocation is this start's alone."""
        deployed(harness)
        new = harness.build(harness.push())
        pid = int((harness.state / "next-pid").read_text()) + 1
        good = {"message": "starting", "build": new, "child_containment": "required"}
        with (harness.state / "journal").open("a") as journal:
            for record in (good, {"message": "consuming"}):
                journal.write(f"inv-older\t{pid}\t{json.dumps(record)}\n")
                journal.write(f"inv-{pid}\t1\t{json.dumps(record)}\n")
        result = harness.deploy(FAKE_DIES_ON=new)
        assert result.returncode == 1, result.stdout + result.stderr

    def test_the_wait_outlasts_the_units_stop(self):
        """The core's default is 120 s. A start can wait on the GCS preflight's retries,
        and the operator's own value still wins."""
        assert sourced('echo "$PROCESSOR_DEPLOY_VERIFY_SECONDS"') == "300"
        read = 'echo "$PROCESSOR_DEPLOY_VERIFY_SECONDS"'
        assert sourced(read, PROCESSOR_DEPLOY_VERIFY_SECONDS="7") == "7"


class TestTheSmokeRun:
    def test_it_runs_as_the_unit_does(self, harness):
        deployed_calls = harness.deploy()
        assert deployed_calls.returncode == 0, deployed_calls.stderr
        (run,) = [c for c in harness.calls() if c.startswith("systemd-run")]
        for given in (
            "User=processor",
            "Group=processor",
            "EnvironmentFile=/etc/processor/.env",
            "ProtectHome=yes",
            "ProtectSystem=strict",
            "PrivateTmp=yes",
            "NoNewPrivileges=yes",
            "LoadCredential=gcs-writer-key:/etc/processor/co-gcs-processor-writer.json",
            "LoadCredential=status-checkin-key:/etc/processor/status-checkin.key",
            # CR 1 (#39): without the fallback, a missing key fails the transient unit
            # (exit 243) where the service itself starts, liveness off.
            r"SetCredential=status-checkin-key:\n",
            # systemd-run does not expand %d.
            "Environment=GOOGLE_APPLICATION_CREDENTIALS="
            "/run/credentials/processor-smoke.service/gcs-writer-key",
        ):
            assert f"-p {given} " in run, given
        assert "%d" not in run
        assert run.endswith("scripts/smoke_scratch_bus.py")

    def test_it_never_reads_the_cores_unit_list(self, harness):
        """The core calls verify in a loop that reads the units from stdin, which
        ``systemd-run --pipe`` would hand on, and the units after ours would be lost.
        Ours sorts last today, so the order is reversed here. From version 4 the core
        guards it too, so this passes with either guard."""
        harness.stub("sort", '#!/usr/bin/env bash\nexec /usr/bin/sort -r "$@"\n')
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        assert "processor-drift.service changed but is not verified" in result.stderr

    def test_a_switch_back_smokes_with_the_old_builds_own_unit(self, harness):
        deployed(harness)
        unit = (REPO / "deploy" / SERVICE).read_text()
        changed = unit.replace("ProtectHome=yes", "ProtectHome=tmpfs")
        assert changed != unit
        new = harness.build(harness.push({f"deploy/{SERVICE}": changed}))
        assert harness.deploy(FAKE_SMOKE_FAIL_ON=new).returncode == 1
        first, second = [c for c in harness.calls() if c.startswith("systemd-run")]
        assert "ProtectHome=tmpfs" in first and "ProtectHome=yes" in second
        assert harness.installed(SERVICE) == harness.rehome(unit)


class TestWhatRunsAfterwards:
    """A plain redeploy of a build already proved restarts nothing, and the core still
    says ``live is on <build>`` and exits 0. ``post_verify`` says what runs. A build
    never proved is marked, and the redeploy proves it (core version 4, #280)."""

    def test_a_redeploy_proves_a_build_the_last_deploy_left_unproved(self, harness):
        """Core version 3 restarted nothing here, and exited 0."""
        proved = deployed(harness)
        harness.push()
        harness.stub("systemd-run", "#!/usr/bin/env bash\nexit 1\n")
        assert harness.deploy().returncode == 4
        assert harness.target("live") == f"releases/{proved}", "switched back, unproved"
        assert harness.target("live.unproved") == f"releases/{proved}"
        harness.stub("systemd-run", SYSTEMD_RUN)
        harness.reset_log()
        result = harness.deploy(proved)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "restarted processor.service" in result.stderr
        assert verdict(harness, proved) in journaled(harness)
        assert harness.target("live.unproved") is None

    def test_a_redeploy_proves_a_build_switched_to_and_never_restarted(self, harness):
        """What an interrupt after the switch leaves, reached by ``--no-restart``."""
        old = deployed(harness)
        old_pid = (harness.state / f"{SERVICE}.pid").read_text()
        new = harness.build(harness.push())
        assert harness.deploy("--no-restart").returncode == 0
        assert harness.target("live") == f"releases/{new}"
        assert harness.target("live.unproved") == f"releases/{old}"
        assert (harness.state / f"{SERVICE}.pid").read_text() == old_pid
        harness.reset_log()
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        assert verdict(harness, new) in journaled(harness)
        assert (harness.state / f"{SERVICE}.pid").read_text() != old_pid
        assert harness.target("live.unproved") is None

    def test_the_drift_check_reads_the_mark_the_core_leaves(self, harness):
        """``processor.drift`` against the core's own mark and lock (#284): a core that
        moves either fails here."""
        old = deployed(harness)
        new = harness.build(harness.push())
        ok = drift.Verdict("ok", "live is main", new)
        assert harness.deploy("--no-restart").returncode == 0
        verdict_ = drift.check_host(ok, harness.root)
        assert verdict_.kind == "unproved"
        assert f"last proved: {old}" in verdict_.body
        assert f"scripts/deploy.sh --verify {new}" in verdict_.body

        # The same look, taken from inside the deploy that proves it.
        seen = harness.tmp / "seen"
        look = (
            "import sys; from pathlib import Path; from processor import drift; "
            "print(drift.check_host(drift.Verdict('ok', '', ''), Path(sys.argv[1])).host)"
        )
        harness.stub(
            "systemd-run",
            SYSTEMD_RUN.replace(
                "\n", f"\n'{sys.executable}' -c \"{look}\" '{harness.root}' >'{seen}'\n", 1
            ),
        )
        result = harness.deploy("--verify", new)
        assert result.returncode == 0, result.stdout + result.stderr
        assert seen.read_text() == "not read: a deploy holds the lock\n"
        assert drift.check_host(ok, harness.root).host == "proved"

    def test_a_redeploy_says_when_the_service_is_down(self, harness):
        build = deployed(harness)
        (harness.state / f"{SERVICE}.active").write_text("failed\n")
        result = harness.deploy()
        assert result.returncode == 0 and f"live is on {build}" in journaled(harness)
        (line,) = [s for s in journaled(harness) if s.startswith("processor is NOT running")]
        assert f"scripts/deploy.sh --verify {build}" in line

    def test_a_redeploy_says_when_an_older_build_still_runs(self, harness):
        """The build was proved, so nothing marks it, and then an older process runs."""
        old = deployed(harness)
        old_pid = (harness.state / f"{SERVICE}.pid").read_text()
        new = harness.build(harness.push())
        assert harness.deploy().returncode == 0
        (harness.state / f"{SERVICE}.pid").write_text(old_pid)
        harness.reset_log()
        assert harness.deploy().returncode == 0
        said = "\n".join(journaled(harness))
        assert f"processor is NOT running {new}" in said and old != new

    def test_verify_restarts_and_proves_it(self, harness):
        build = deployed(harness)
        (harness.state / f"{SERVICE}.active").write_text("failed\n")
        result = harness.deploy("--verify", build)
        assert result.returncode == 0, result.stdout + result.stderr
        assert verdict(harness, build) in journaled(harness)
        assert "NOT running" not in result.stderr

    def test_a_new_hosts_first_deploy_says_the_unit_is_not_enabled(self, harness):
        harness.uninstall(SERVICE)
        for state in ("active", "pid"):
            (harness.state / f"{SERVICE}.{state}").unlink()
        result = harness.deploy()
        assert result.returncode == 0
        assert "sudo systemctl enable --now processor.service" in result.stderr
        assert "processor is NOT running" in result.stderr


class TestTheBuild:
    """Non-editable (#2): the child's Landlock allowlist comes from ``sys.path``, which
    must hold the stdlib and site-packages alone. The core has no ``--no-editable``."""

    def test_the_releases_uv_is_told(self, harness):
        assert harness.deploy().returncode == 0
        release = harness.release(harness.main[-1])
        package = (release / ".venv" / "package").read_text().strip()
        assert package == f"{release}/.venv/lib/python3.12/site-packages/processor/__init__.py"
        assert not [c for c in harness.calls() if "compileall" in c], "src/ is not what runs"

    def test_an_editable_build_is_refused_before_the_switch(self, harness):
        old = deployed(harness)
        new = harness.push()
        result = harness.deploy(FAKE_UV_IGNORES_ENV="1")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "not from its site-packages" in result.stderr
        assert "nothing switched" in result.stderr
        assert harness.target("live") == f"releases/{old}"
        assert not (harness.release(new) / "REVISION").exists(), "rebuilt next time"

    def test_the_sync_goes_through_the_co_pypi_wrapper(self, harness):
        assert harness.deploy().returncode == 0
        (wrapped,) = [c for c in harness.calls() if c.startswith("uv-wrapper ")]
        assert wrapped.startswith("uv-wrapper uv sync --locked --no-dev")
        assert "--link-mode copy" in wrapped  # never the cache's inodes (CR 11 of #2)

    def test_the_import_probe_loads_what_the_service_does(self):
        assert sourced('echo "${IMPORT_MODULES[*]}"') == "processor.__main__ co_core lxml"


class TestThePatchingScripts:
    """Root's patch-due check and daily report run the release's copy of the skill (#272).
    ``git archive`` leaves a submodule out, so ``build_extra`` adds it at the pin."""

    def test_the_release_carries_the_skill_at_its_pin(self, harness):
        deployed(harness)
        pin = harness.skills.bump({f"{SCRIPTS}/patch-due.sh": "echo two\n"})
        # The pull that brought the bump leaves the checkout's own copy behind.
        assert (harness.skills.checkout / SCRIPTS / "patch-due.sh").read_text() == "echo one\n"
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        scripts = harness.root / "live" / SKILLS / SCRIPTS
        assert (scripts / "patch-due.sh").read_text() == "echo two\n"
        assert (scripts / "SKILL_COMMIT").read_text().strip() == pin, "the report names it"

    def test_nothing_else_of_the_submodule_ships(self, harness):
        deployed(harness)
        vendor = harness.root / "live" / SKILLS / "skills"
        assert [p.name for p in vendor.iterdir()] == ["patching-hosts"]

    def _bump_unseen(self, harness) -> str:
        """A bump git's on-demand fetch doesn't bring the checkout: it brings none when
        another worktree fetched origin first (CR 2)."""
        deploy_harness.git(harness.checkout, "config", "fetch.recurseSubmodules", "false")
        return harness.skills.bump({f"{SCRIPTS}/patch-due.sh": "echo two\n"})

    def test_the_deploy_fetches_a_pin_the_checkout_lacks(self, harness):
        deployed(harness)
        before = deploy_harness.git(harness.skills.checkout, "rev-parse", "HEAD")
        self._bump_unseen(harness)
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        script = harness.root / "live" / SKILLS / SCRIPTS / "patch-due.sh"
        assert script.read_text() == "echo two\n"
        after = deploy_harness.git(harness.skills.checkout, "rev-parse", "HEAD")
        assert after == before, "fetched, never checked out"

    def test_a_pin_its_origin_does_not_have_is_refused_before_the_switch(self, harness):
        old = deployed(harness)
        pin = self._bump_unseen(harness)
        harness.skills.origin.rename(harness.tmp / "gone")
        result = harness.deploy()
        assert result.returncode == 1, result.stdout + result.stderr
        assert f"cannot fetch skills commit {pin}" in result.stderr
        assert "nothing switched" in result.stderr
        assert harness.target("live") == f"releases/{old}"

    def test_an_uninitialised_submodule_is_refused_and_the_remedy_works(self, harness):
        old = deployed(harness)
        checkout = harness.skills.checkout
        subprocess.run(["rm", "-rf", "--", str(checkout)], check=True)
        checkout.mkdir()
        self._bump_unseen(harness)
        result = harness.deploy()
        assert result.returncode == 1, result.stdout + result.stderr
        assert f"git submodule update --init -- {SKILLS}" in result.stderr
        assert "nothing switched" in result.stderr
        assert harness.target("live") == f"releases/{old}"
        # The remedy, from a checkout still behind main: it brings HEAD's pin, not the build's.
        deploy_harness.git(harness.checkout, "submodule", "init", "--", SKILLS)
        url = f"submodule.{SKILLS}.url"
        deploy_harness.git(harness.checkout, "config", url, str(harness.skills.origin))
        file_ok = ("-c", "protocol.file.allow=always")
        deploy_harness.git(
            harness.checkout, *file_ok, "submodule", "update", "--init", "--", SKILLS
        )
        assert harness.deploy().returncode == 0

    @pytest.mark.parametrize("name", ["patch-due", "report", "install-due", "install-report"])
    def test_a_skill_without_a_units_script_deploys_and_says_so(self, harness, name):
        """A rollback to a build whose pin is older than a script must not be refused for
        it (CR 1): the service matters more than its monitoring."""
        (harness.skills.origin / SCRIPTS / f"{name}.sh").unlink()
        harness.skills.bump({"skills/other/SKILL.md": "moved\n"})
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        (said,) = [s for s in journaled(harness) if "patching" in s]
        assert f"no {name}.sh" in said and "fail until" in said


class TestTheInstalledPatchingUnits:
    """``--check``, after every deploy: a release may bring new templates, and only an
    install puts them in /etc. A note; the units keep running meanwhile."""

    UNITS = ("patching-hosts-due.service", "patching-hosts-report.service")

    def test_both_installers_check_through_live(self, harness):
        result = harness.deploy()
        assert result.returncode == 0
        live = harness.root / "live"
        scripts = f"{live}/{SKILLS}/{SCRIPTS}"
        assert [c for c in harness.calls() if c.startswith("sudo bash")] == [
            f"sudo bash {scripts}/install-{name}.sh --host co-processor"
            f" --scripts-dir {scripts} --config {live}/.skills/patching-hosts --check"
            for name in ("due", "report")
        ]
        assert "patching" not in "\n".join(journaled(harness))

    @pytest.mark.parametrize("unit", UNITS)
    def test_one_that_would_change_is_named_with_the_remedy(self, harness, unit):
        result = harness.deploy(FAKE_UNITS_DIFFER=unit)
        assert result.returncode == 0, "a note, never a rollback"
        (said,) = [s for s in journaled(harness) if unit in s]
        assert "Service.ExecStart" in said and "docs/PATCHING.md" in said
        name = unit.removeprefix("patching-hosts-").removesuffix(".service")
        assert f"install-{name}.sh" in said

    def test_a_comment_alone_can_wait(self, harness):
        """The skill's own word for it (gregoryfoster/skills#849)."""
        assert harness.deploy(FAKE_COMMENTS_DIFFER=" ".join(self.UNITS)).returncode == 0
        assert "patching" not in "\n".join(journaled(harness))

    def test_a_check_that_could_not_run_says_why(self, harness):
        assert harness.deploy(FAKE_CHECK_REFUSES="1").returncode == 0
        said = [s for s in journaled(harness) if "ERROR no line for co-processor" in s]
        assert len(said) == 2
        # An installer older than --scripts-dir refuses the re-install too (CR 4).
        assert all("cannot be checked" in s and "Re-install" not in s for s in said)

    def test_a_release_from_before_this_says_the_units_are_broken(self, harness):
        """A rollback to a release already built has no scripts for root's units."""
        build = deployed(harness)
        vendor = harness.root / "releases" / build / SKILLS
        for path in (vendor.parent, vendor, *vendor.rglob("*")):
            path.chmod(0o755)
        subprocess.run(["rm", "-rf", "--", str(vendor / "skills")], check=True)
        assert harness.deploy().returncode == 0
        (said,) = [s for s in journaled(harness) if "patching" in s]
        assert build in said and "fail until" in said
        assert not [c for c in harness.calls() if c.startswith("sudo bash")]

    def test_both_are_checked_when_the_service_is_down_too(self, harness):
        deployed(harness)
        (harness.state / f"{SERVICE}.active").write_text("failed\n")
        assert harness.deploy(FAKE_UNITS_DIFFER=self.UNITS[1]).returncode == 0
        said = "\n".join(journaled(harness))
        assert "processor is NOT running" in said and self.UNITS[1] in said

    def test_the_pinned_skills_installers_take_the_same_options(self, tmp_path):
        """The real ones, installing under a root of their own: a bump that renames an
        option the hook gives them fails here, not on the host."""
        live = tmp_path / "live"
        archive = subprocess.run(
            ["git", "-C", str(REPO / SKILLS), "archive", "HEAD", "skills/patching-hosts"],
            check=True, capture_output=True,
        )  # fmt: skip
        vendor = tmp_path / "releases" / "one" / SKILLS
        vendor.mkdir(parents=True)
        subprocess.run(["tar", "-x", "-C", str(vendor)], input=archive.stdout, check=True)
        knob = tmp_path / "releases" / "one" / ".skills" / "patching-hosts"
        knob.parent.mkdir()
        knob.write_text((REPO / ".skills" / "patching-hosts").read_text())
        live.symlink_to("releases/one")
        scripts, host = live / SKILLS / SCRIPTS, tmp_path / "host"
        host.mkdir()
        for name in ("due", "report"):
            command = [
                "bash", f"{scripts}/install-{name}.sh", "--host", "co-processor",
                "--scripts-dir", str(scripts), "--config", f"{live}/.skills/patching-hosts",
                "--root", str(host),
            ]  # fmt: skip
            for extra, changed in (([], 2), (["--check"], 0)):
                ran = subprocess.run([*command, *extra], capture_output=True, text=True)
                assert ran.returncode == 0, ran.stderr
                assert len(json.loads(ran.stdout)["changed"]) == changed
            unit = host / "etc/systemd/system" / f"patching-hosts-{name}.service"
            assert f"ExecStart=/bin/bash {scripts}/" in unit.read_text(), "through live"


class TestTheDriftUnits:
    """The drift check watches the deploy; it never decides one (#35)."""

    def test_a_new_timer_is_enabled_once_the_deploy_verifies(self, harness):
        for name in DRIFT_UNITS:
            harness.uninstall(name)
        result = harness.deploy()
        assert result.returncode == 0, result.stdout + result.stderr
        calls = harness.calls()
        enable = calls.index("sudo systemctl enable --now processor-drift.timer")
        assert enable > max(i for i, c in enumerate(calls) if c.startswith("systemd-run"))
        assert "processor-drift.timer" in harness.enabled()

    def test_a_switched_back_deploy_never_enabled_it(self, harness):
        deployed(harness)
        for name in DRIFT_UNITS:
            harness.uninstall(name)
        new = harness.build(harness.push())
        assert harness.deploy(FAKE_DIES_ON=new).returncode == 1
        assert not [c for c in harness.calls() if "enable --now" in c]
        assert not [name for name in DRIFT_UNITS if harness.installed(name)]

    def test_a_timer_already_installed_is_never_enabled_again(self, harness):
        """An operator's ``systemctl disable --now processor-drift.timer`` sticks."""
        assert harness.deploy().returncode == 0
        assert not [c for c in harness.calls() if "enable --now" in c]

    def test_its_service_is_neither_started_nor_verified(self, harness):
        result = harness.deploy()
        assert result.returncode == 0
        assert "processor-drift.service changed but is not verified" in result.stderr
        started = r"(re)?start processor-drift\.service"
        assert not [c for c in harness.calls() if re.search(started, c)]


def test_the_jobs_the_gate_requires_run_on_a_push_to_main():
    """A job renamed in ci.yml must change CI_JOBS too. A job added need not: every job
    a run lists counts."""
    required = sourced('printf "%s\\n" "${CI_JOBS[@]}"').splitlines()
    assert required == ["lint", "test"]
    assert sourced('echo "$CI $CI_WORKFLOW $GITHUB_REPO"') == ("github ci.yml CannObserv/processor")
    workflow = yaml.safe_load(CI_WORKFLOW.read_text())
    assert "main" in workflow[True]["push"]["branches"]  # `on:` loads as True
    for name in required:
        (job,) = [j for k, j in workflow["jobs"].items() if j.get("name", k) == name]
        assert "if" not in job, f"{name} may be skipped on a push"


def test_a_failed_required_job_is_refused_with_nothing_built(harness):
    """Our CI settings through the core's gate; the gate itself is tested upstream."""
    jobs = [{"name": n, "status": "completed", "conclusion": c}
            for n, c in (("lint", "success"), ("test", "failure"))]  # fmt: skip
    (harness.fake / "ci" / "default-jobs.json").write_text(json.dumps({"jobs": jobs}))
    result = harness.deploy()
    assert result.returncode == 1 and "test (failure)" in result.stderr
    assert not (harness.root / "releases").exists()
