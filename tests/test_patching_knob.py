"""The patching-hosts knob reads clean, and keeps the decisions it records (#77).

``.skills/patching-hosts`` is what the vendored ``patching-hosts`` skill reads to
learn what only this repo's owner knows: the window, the service the reboot chain
stops, the origins its maintenance lane follows. **A malformed line makes the host
report-only** until it is fixed, which reads as "nothing to do" at the next weekly
run rather than as an error, so the skill's own reader is run here. CI initialises
the submodule (tests/test_skills.py walks it too), so a missing reader fails.

The rest are pure parses of it and of the files it must agree with. Ported from
CannObserv/broker#67.

**A prune stage's soak ending stays green** (#143, ported from CannObserv/archiver#375):
a ``disabled:`` or ``removed:`` line's review-by date is its soak, and the reader
reports its passing as ``soak-ended``, the prompt for the next stage, not a deadline
for every change's CI. Every other expired exception stays red, a ``purged:`` line's
``expired-exception`` included (the skill's knob.md and pruning.md, #636).
"""

import json
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
KNOB = ROOT / ".skills" / "patching-hosts"
READ_KNOB = ROOT / "skills" / "patching-hosts" / "scripts" / "read-knob.sh"
APT = ROOT / "deploy" / "apt"
HOST = "co-processor"
#: Prune stages whose review-by date is a soak, not a deadline (pruning.md).
PRUNE_STAGES = ("disabled:", "removed:")
#: Each stage line's ``<stage>:<component>`` prefix (pruning.md § The calendar).
STAGES = ("disabled:", "removed:", "purged:")


def _words(raw: str) -> list[str]:
    """One line's directive words. ``#`` opens a comment at a line's start or after
    whitespace (the skill's knob.md), so a command keeps a bare ``#``."""
    words = []
    for word in raw.split():
        if word.startswith("#"):
            break
        words.append(word)
    return words


def _directives() -> list[list[str]]:
    """Each directive line's words."""
    return [words for raw in KNOB.read_text().splitlines() if (words := _words(raw))]


def _named(directive: str) -> list[list[str]]:
    return [words[1:] for words in _directives() if words[0] == directive]


def _resolved(*args: str, knob: Path = KNOB) -> dict:
    assert READ_KNOB.is_file(), f"{READ_KNOB} missing: run `bash .skills/doctor.sh`"
    out = subprocess.run(
        ["bash", str(READ_KNOB), "--config", str(knob), "--host", HOST, *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def _unexpected(knob: dict) -> list[dict]:
    """Every finding but a prune stage's soak ending, which the probe reports."""
    soaking = {e["line"] for e in knob["exception"] if e["what"].startswith(PRUNE_STAGES)}
    return [f for f in knob["findings"] if not (f["kind"] == "soak-ended" and f["line"] in soaking)]


def _with_line(tmp_path: Path, line: str) -> Path:
    """The real knob plus one line, so a synthetic exception is read in context. Its
    ``<what>`` must be one the knob doesn't declare: a keyed line replaces another."""
    text = KNOB.read_text()
    # Appended after a ``[host <glob>]`` header, the line would land in its scope.
    assert not re.search(r"^\s*\[", text, re.M), "the knob has a section: place the line"
    knob = tmp_path / "patching-hosts"
    knob.write_text(text.rstrip("\n") + f"\n{line}\n")
    return knob


def test_the_knob_reads_clean() -> None:
    knob = _resolved()
    assert _unexpected(knob) == []
    assert not any(
        e["expired"] for e in knob["exception"] if not e["what"].startswith(PRUNE_STAGES)
    )
    assert knob["report_only"] is False, knob["report_only_reasons"]
    assert knob["class"]["value"] == "production"
    assert knob["posture"]["value"] == "scheduled"
    assert knob["cadence"]["value"] == "weekly"
    assert knob["cadence"]["line"] is not None, "cadence is stated, not defaulted"


@pytest.mark.parametrize("what", ["disabled:redis", "removed:qdrant"])
def test_a_prune_soak_ending_stays_green(tmp_path: Path, what: str) -> None:
    """Once a ``disabled:`` or ``removed:`` date passes, the probe reports the
    component again: the prompt for the next stage. CI must not go red on that
    date, for every unrelated change, while the next stage waits its turn."""
    knob = _resolved(
        "--today", "2026-11-02", knob=_with_line(tmp_path, f"exception {what} 2026-11-01 soak")
    )
    assert [f["kind"] for f in knob["findings"]] == ["soak-ended"]
    assert _unexpected(knob) == []


@pytest.mark.parametrize("what", ["purged:ollama", "keep:postgres", "not-restarter:x.service"])
def test_any_other_expired_exception_stays_red(tmp_path: Path, what: str) -> None:
    """A ``purged:`` line has no next stage: its date is a recheck, and its passing
    is a lapse like any other exception's."""
    knob = _resolved(
        "--today", "2026-11-02", knob=_with_line(tmp_path, f"exception {what} 2026-11-01 lapse")
    )
    assert [f["kind"] for f in _unexpected(knob)] == ["expired-exception"]


def test_the_knobs_own_soaks_end_green() -> None:
    """The day after this knob's last prune soak, it still reads clean."""
    soaks = [
        date.fromisoformat(words[1])
        for words in _named("exception")
        if words[0].startswith(PRUNE_STAGES)
    ]
    if not soaks:
        pytest.skip("no disabled: or removed: soak declared")
    knob = _resolved("--today", (max(soaks) + timedelta(days=1)).isoformat())
    assert _unexpected(knob) == []
    assert {f["kind"] for f in knob["findings"]} == {"soak-ended"}


def test_no_exception_reason_is_cut_short_by_a_comment() -> None:
    """``#`` after whitespace opens a comment, so it would end a reason early."""
    for raw in KNOB.read_text().splitlines():
        if raw.startswith("exception "):
            assert " ".join(_words(raw)) == " ".join(raw.split()), (
                f"' #' opens a comment, cutting this reason short: {raw}"
            )


def test_the_dormant_components_are_purged() -> None:
    """docker and nginx shipped with the exeuntu image and were never used here:
    disabled 2026-11-17, then purged from a savepoint 2026-11-26 (#143), so each
    carries one ``purged:`` line and no other stage, never ``keep:``. Drift from the
    image until it stops shipping them (CannObserv/provisioner#164)."""
    stages = [words[0] for words in _named("exception") if words[0].startswith(STAGES)]
    assert sorted(stages) == ["purged:docker", "purged:nginx"], stages
    assert not [words for words in _named("exception") if words[0].startswith("keep:")]


def test_the_window_is_the_owners() -> None:
    """The cohort operator's Tuesday and Friday cycles (#168, #216): each launches
    at 12:00Z and plans a host only on a window that opens after the launch and
    closes the same day. Clear of the broker's Mon 23:00-05:00, so the two hosts
    never patch at once. Every step must fit inside one. Two weekday lines are a
    list, both kept (the skill's knob.md)."""
    window = _resolved()["window"]
    assert [(w["weekday"], w["start"], w["end"]) for w in window] == [
        ("Tue", "14:00", "23:59"),
        ("Fri", "14:00", "23:59"),
    ]


def test_the_host_reports_daily_to_the_inventory_service() -> None:
    """The operator plans a host only on a reading under 36 h old (#168; the skill's
    report.md). ``<vm>`` is the exe.dev VM's name, never read from ``hostname``; the
    key file is root's, installed by the owner, and nothing here reads it. ``at`` is
    the operator's named time (#181, gregoryfoster/skills#753): 20 min before its
    12:00Z launch, the 5-min fixed delay plus the run's ``TimeoutStartSec=15min``."""
    report = _resolved()["report"]
    assert report is not None, "the knob has no report line"
    assert (report["vm"], report["url"], report["key_file"], report["at"]) == (
        "co-processor",
        "http://provisioner:9000",
        "/etc/patching-hosts/inventory-key",
        "11:40",
    )


def test_the_patch_due_check_reuses_co_processor_patching() -> None:
    """The skill's hourly patch-due check (#199, gregoryfoster/skills#625) checks in to
    the monitor #113's check used, ``co-processor-patching``, on CannObserv/status#95.
    The key file is the skill's default: a root-owned copy of the tenant's key, which
    the owner installs and nothing here reads. The URL is the skill's default co-status
    base."""
    due = _resolved()["patch_due"]
    assert due is not None, "the knob has no patch-due line"
    assert (due["monitor"], due["key_file"], due["url"]) == (
        "01M6RKA237BX5MMWH0CM4V599E",
        "/etc/patching-hosts/status-checkin.key",
        "http://status:9000/api/v1/monitors",
    )


def test_no_quiet_range_is_declared() -> None:
    """processor-drift.timer's ticks drift (OnUnitActiveSec=1h), so no fixed range
    fits them; liveness runs inside the service."""
    assert _named("quiet") == []


def test_no_knob_command_escalates() -> None:
    """``health`` and ``inflight`` run as the invoking user by design; a ``sudo`` in
    one would hand root to whoever commits the knob."""
    commands = [" ".join(words) for words in _named("health") + _named("inflight")]
    assert commands, "the knob declares no health line"
    for command in commands:
        for word in ("sudo", "runuser", "pkexec", "systemd-run", "/etc/processor"):
            assert word not in command, f"{word!r} in a knob command: {command}"


def test_the_reboot_chain_stops_the_service() -> None:
    assert _named("service") == [["processor.service"]]


def test_the_scratch_redis_is_no_datastore() -> None:
    """``localhost:6379`` holds smoke-run data only (#252): no recovery point. Its packages stay
    the skill's default ``redis`` held step, since their postinst restarts it."""
    assert _named("datastore") == []
    assert _named("backup") == []
    assert not any(words[-1] == "redis" for words in _named("hold"))


def test_each_third_party_source_is_followed_by_its_site() -> None:
    """A third-party origin with no line is a finding. NodeSource is named by its
    site: its ``o=`` field, ``. nodistro``, is aptly's generic one."""
    sources = (APT / "nodesource.sources").read_text()
    nodesource = re.search(r"^URIs: https://([^/]+)/", sources, re.M)
    tailscale = re.search(r"^Pin: origin (\S+)$", (APT / "tailscale.pref").read_text(), re.M)
    assert nodesource and tailscale
    assert sorted(_named("origin")) == sorted([[nodesource[1], "follow"], [tailscale[1], "follow"]])


def test_tailscale_is_its_own_held_step() -> None:
    """Its postinst restarts tailscaled, which carries the only path to the broker."""
    assert _named("hold") == [["tailscale", "tailscale"]]


def test_the_release_tree_is_this_repos() -> None:
    """``/srv/processor/live`` is an extract with no git origin, so the probe can't
    name its language-dependency owner without this line."""
    assert _named("owner") == [["/srv/processor/live", "self"]]


def test_the_language_read_finds_the_live_lock() -> None:
    """The weekly window is the human read of the live ``uv.lock`` (#75). The probe
    finds a tree only through a unit's ``WorkingDirectory=``: one that holds no
    lockfile drops the tree, and the class still reads complete. So every unit runs
    from the link ``scripts/deploy.sh`` switches, and the ``owner`` line labels that
    tree ``self``, which points the record at this repo's lock audit."""
    core = (ROOT / "scripts" / "deploy.sh").read_text()
    hooks = (ROOT / "scripts" / "deploy_hooks.sh").read_text()
    assert 'ROOT="$(knob ROOT "/srv/$PROJECT")"' in core, "the core's ROOT default moved"
    assert '"$ROOT"/live) echo live ;;' in core, "the core's live link moved"
    project = re.search(r"^PROJECT=(\S+)$", hooks, re.M)
    assert project, "deploy_hooks.sh names no PROJECT"
    live = f"/srv/{project[1]}/live"

    units = sorted((ROOT / "deploy").glob("*.service"))
    dirs = {
        unit.name: line.removeprefix("WorkingDirectory=")
        for unit in units
        for line in unit.read_text().splitlines()
        if line.startswith("WorkingDirectory=")
    }
    assert set(dirs) == {
        "processor.service",
        "processor-drift.service",
    }
    assert set(dirs.values()) == {live}, dirs
    assert [path for path, _ in _named("owner")] == [live]


def _patching_steps() -> str:
    """§ Patching's numbered run, from "This host's run" to the next paragraph."""
    patching = (ROOT / "docs" / "PATCHING.md").read_text()
    assert "\n## Patching\n" in patching, "PATCHING.md has no ## Patching"
    section = patching.split("\n## Patching\n", 1)[1].split("\n## ", 1)[0]
    assert "**This host's run**" in section, "§ Patching has no **This host's run**"
    run = section.split("**This host's run**", 1)[1]
    return run.split("\n\n**", 1)[0]


def test_the_runbook_takes_the_language_read() -> None:
    """The probe audits the lock only under ``--refresh-into`` (readings.md); the
    dry run and ``--post-boot`` never do. Without it, the run's other probes list the
    class in ``not_read``, and no probe reads the lock, so the runbook names it (#75)."""
    steps = _patching_steps()
    assert re.search(r"^\d+\. .*`probe\.sh --refresh-into <dir>`", steps, re.M), steps


def test_the_runbook_sections_exist() -> None:
    """AGENTS.md and docs/SKILLS.md link PATCHING.md's sections by anchor; links from
    before #126 reach them through DEPLOYMENT.md's stubs, so both keep the headings."""
    patching = (ROOT / "docs" / "PATCHING.md").read_text()
    for heading in ("## Patching", "### Patching Node"):
        assert re.search(rf"^{heading}$", patching, re.M), heading
    deployment = (ROOT / "docs" / "DEPLOYMENT.md").read_text()
    for heading in ("### Patching", "### Node.js (agent tooling only)"):
        assert re.search(rf"^{re.escape(heading)}$", deployment, re.M), heading


def test_the_gate_reads_the_extraction_and_the_unit() -> None:
    """The reboot chain's gate waits on ``inflight``, and each held step polls
    ``health`` until it passes twice: dropping either reads clean but blinds them."""
    assert [" ".join(words) for words in _named("inflight")] == [
        "pgrep -c -u processor -f 'processor\\._child' || true"
    ]
    assert ["systemctl", "is-active", "--quiet", "processor.service"] in _named("health")
