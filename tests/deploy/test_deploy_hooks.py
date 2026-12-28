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
- ``uv sync`` records where it put the package, editable or not.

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
from pathlib import Path

import pytest
import yaml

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
        Ours sorts last today, so the order is reversed here."""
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
    """A plain redeploy of the build live already names restarts nothing, and the core
    still says ``live is on <build>`` and exits 0. ``post_verify`` says what runs."""

    def test_a_redeploy_says_when_the_service_is_down(self, harness):
        build = deployed(harness)
        (harness.state / f"{SERVICE}.active").write_text("failed\n")
        result = harness.deploy()
        assert result.returncode == 0 and f"live is on {build}" in journaled(harness)
        (line,) = [s for s in journaled(harness) if s.startswith("processor is NOT running")]
        assert f"scripts/deploy.sh --verify {build}" in line

    def test_a_redeploy_says_when_an_older_build_still_runs(self, harness):
        """A deploy killed between the switch and the restart, then "deploy again"."""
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
