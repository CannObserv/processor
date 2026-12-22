"""``posture scheduled``: nothing patches the host between runs (#168).

Each of the cohort operator's runs takes everything, ``-security`` included, so the apt
timers stay masked and ``APT::Periodic::Enable`` reads ``0``: the image's own state,
from its ``docker-disable-periodic-update``, once #113's ``processor-periodic`` is gone.
A timer left on would run ``unattended-upgrade`` between runs, and ``apply.sh``
refuses a step whose span meets ``apt-daily-upgrade.timer``'s range.

#113's three files (``processor-periodic``, both ``processor-window.conf`` drop-ins)
are removed from ``deploy/`` and from the host. The way back to ``automatic`` is in
git history (docs/PATCHING.md § Patching).

Pure assertions run everywhere. Live ones skip off ``co-processor``, decided by the
hostname, never by the file (broker#79).
"""

import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
NODE = "co-processor"
TIMERS = ("apt-daily.timer", "apt-daily-upgrade.timer")
#: #113's files, tracked and installed, all gone under ``scheduled``.
AUTOMATIC_FILES = {
    DEPLOY / "apt" / "apt.conf.d" / "processor-periodic": Path(
        "/etc/apt/apt.conf.d/processor-periodic"
    ),
    **{
        DEPLOY / f"{timer}.d" / "processor-window.conf": Path(
            f"/etc/systemd/system/{timer}.d/processor-window.conf"
        )
        for timer in TIMERS
    },
}


def _on_node() -> bool:
    return socket.gethostname() == NODE


def _apt_config() -> dict[str, str]:
    apt_config = shutil.which("apt-config")
    if apt_config is None:
        pytest.skip("apt-config not available on this host")
    out = subprocess.run(
        [
            apt_config,
            "shell",
            "E",
            "APT::Periodic::Enable",
            "R",
            "Unattended-Upgrade::Automatic-Reboot",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return dict(re.findall(r"^(\w)='([^']*)'$", out, re.M))


# --- the tracked side ---


@pytest.mark.parametrize("tracked", AUTOMATIC_FILES, ids=lambda p: str(p.relative_to(DEPLOY)))
def test_the_automatic_files_are_not_tracked(tracked: Path) -> None:
    """Back in ``deploy/``, deploy.sh would compare them against a host that has none."""
    assert not tracked.exists(), f"{tracked} is #113's: posture is scheduled"


# --- on the node ---


@pytest.mark.parametrize("tracked", AUTOMATIC_FILES, ids=lambda p: str(p.relative_to(DEPLOY)))
def test_live_automatic_file_is_not_installed(tracked: Path) -> None:
    if not _on_node():
        pytest.skip(f"not {NODE}")
    installed = AUTOMATIC_FILES[tracked]
    assert not installed.exists(), f"{installed} left from #113 (docs/PATCHING.md § Patching)"


def test_live_apt_periodic_is_off() -> None:
    """``Enable "0"`` stops every periodic job, whatever ``20auto-upgrades`` says.
    ``Automatic-Reboot`` true would make ``apply.sh`` refuse the host."""
    if not _on_node():
        pytest.skip(f"not {NODE}")
    resolved = _apt_config()
    assert resolved["E"] == "0", resolved
    assert resolved.get("R", "false") != "true", resolved


@pytest.mark.parametrize("timer", TIMERS)
def test_live_apt_timer_is_masked(timer: str) -> None:
    """Masked, not only disabled: a package's postinst can enable a timer again."""
    if not _on_node():
        pytest.skip(f"not {NODE}")
    state = subprocess.run(
        ["systemctl", "is-enabled", timer], capture_output=True, text=True
    ).stdout.strip()
    assert state == "masked", f"{timer} is {state}"


# --- both sides of the node check, on any host (broker#79) ---


def _outcome_of(test, *args) -> BaseException | None:
    try:
        test(*args)
    except (pytest.skip.Exception, pytest.fail.Exception, AssertionError) as outcome:
        return outcome
    return None


def _pretend(monkeypatch, *, on_node: bool) -> None:
    monkeypatch.setattr(sys.modules[__name__], "_on_node", lambda: on_node)


def test_live_file_check_fails_on_the_node_when_present(tmp_path, monkeypatch) -> None:
    tracked = next(iter(AUTOMATIC_FILES))
    present = tmp_path / "processor-periodic"
    present.write_text("")
    monkeypatch.setitem(AUTOMATIC_FILES, tracked, present)
    _pretend(monkeypatch, on_node=True)
    assert isinstance(
        _outcome_of(test_live_automatic_file_is_not_installed, tracked), AssertionError
    )


def test_live_file_check_skips_off_the_node(monkeypatch) -> None:
    _pretend(monkeypatch, on_node=False)
    outcome = _outcome_of(test_live_automatic_file_is_not_installed, next(iter(AUTOMATIC_FILES)))
    assert isinstance(outcome, pytest.skip.Exception)
