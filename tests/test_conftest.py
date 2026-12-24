"""The suite's isolation (#252): from another suite on this VM, and between its own tests.

Each test runs real pytest sessions on a copy of ``tests/conftest.py``: what it guards is a
whole session's state, which a test inside that session can't leave broken to look at.
"""

import importlib.util
import os
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable
from pathlib import Path

import pytest

CONFTEST = Path(__file__).with_name("conftest.py")
_spec = importlib.util.spec_from_file_location("conftest_under_test", CONFTEST)
conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conftest)


@pytest.fixture
def session(tmp_path: Path):
    """Start a pytest session in a new directory, on this suite's conftest and ``code``."""
    started: list[subprocess.Popen] = []

    def start(name: str, code: str) -> subprocess.Popen:
        root = tmp_path / name
        root.mkdir()
        shutil.copy(CONFTEST, root)
        (root / "pytest.ini").write_text("[pytest]\n")
        (root / "test_inner.py").write_text(textwrap.dedent(code))
        proc = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
             "--basetemp", str(root / "tmp"), str(root)],
            cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )  # fmt: skip
        started.append(proc)
        return proc

    yield start
    for proc in started:
        if proc.poll() is None:
            proc.kill()
        proc.communicate()


def _wait(ready: Callable[[], bool], what: str, *sessions: subprocess.Popen) -> None:
    """Until ``ready()``; fails at once, with its output, if one of ``sessions`` exits."""
    deadline = time.monotonic() + 30
    while not ready():
        for proc in sessions:
            assert proc.poll() is None, f"a session exited before {what}:\n{proc.stdout.read()}"
        assert time.monotonic() < deadline, f"not within 30 s: {what}"
        time.sleep(0.05)


def _listening(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except ConnectionRefusedError:
        return False
    return True


def test_a_test_that_leaves_pytest_undumpable_fails_and_the_next_one_does_not(session) -> None:
    # Undumpable, this process hides /proc/<pid>/environ from its own children, so
    # test_child.py's control for that read fails in whichever test runs later.
    proc = session(
        "guard",
        """
        import os
        from pathlib import Path

        from processor._contain import make_undumpable


        def test_leaves_it():
            make_undumpable()


        def test_next():
            assert Path(f"/proc/{os.getpid()}/environ").stat().st_uid == os.getuid()
        """,
    )
    out, _ = proc.communicate(timeout=30)
    assert "2 passed, 1 error" in out, out
    assert "ERROR test_inner.py::test_leaves_it" in out, out
    assert "left the pytest process undumpable" in out, out


# Both sessions hold their server until told to stop, so the two are up at once.
HOLDS_ITS_SERVER = """
    import time
    from pathlib import Path

    HERE = Path(__file__).parent


    def test_holds_its_server(scratch_bus):
        (HERE / "port.tmp").write_text(str(scratch_bus.port))
        (HERE / "port.tmp").rename(HERE / "port")
        deadline = time.monotonic() + 60
        while not (HERE / "stop").exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
"""


@pytest.mark.integration
def test_two_sessions_at_once_never_share_a_server(session, scratch_bus, tmp_path) -> None:
    """In CI both take the service container: one runner runs one suite."""
    procs = {name: session(name, HOLDS_ITS_SERVER) for name in ("a", "b")}
    _wait(
        lambda: all((tmp_path / n / "port").exists() for n in procs),
        "both servers up",
        *procs.values(),
    )
    ports = [int((tmp_path / n / "port").read_text()) for n in procs]
    assert all(_listening(port) for port in ports)
    for name in procs:
        (tmp_path / name / "stop").touch()
    for proc in procs.values():
        out, _ = proc.communicate(timeout=30)
        assert proc.returncode == 0, out

    distinct = {scratch_bus.port, *ports}
    if scratch_bus.private:
        assert len(distinct) == 3 and 6379 not in distinct
        assert not any(_listening(port) for port in ports), "a session left its server running"
    else:
        assert distinct == {6379}


@pytest.mark.integration
def test_a_killed_session_leaves_no_server_behind(session, scratch_bus, tmp_path) -> None:
    proc = session("killed", HOLDS_ITS_SERVER)
    _wait((tmp_path / "killed" / "port").exists, "the server up", proc)
    port = int((tmp_path / "killed" / "port").read_text())
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    if scratch_bus.private:
        _wait(lambda: not _listening(port), "the killed session's server gone")
    else:
        assert _listening(port), "CI's service container is not a session's to stop"


def test_a_port_lost_to_another_process_is_tried_again(tmp_path, monkeypatch, hung_status) -> None:
    # Between the probe and the server's bind, anything can take the port: here a
    # listener that never answers, then a free port. The "server" is a stub: CI has none.
    taken = int(hung_status.rpartition(":")[2])
    assert conftest._server_pid(taken) is None

    tries: list[int] = []
    real_popen = subprocess.Popen

    def popen(command, **kwargs) -> subprocess.Popen:
        tries.append(int(command[command.index("--port") + 1]))
        code = "raise SystemExit(1)" if len(tries) == 1 else "import time; time.sleep(60)"
        started.append(real_popen([sys.executable, "-c", code], **kwargs))
        return started[-1]

    started: list[subprocess.Popen] = []
    monkeypatch.setattr(conftest.subprocess, "Popen", popen)
    # The first port is somebody else's server; the second is ours.
    monkeypatch.setattr(
        conftest, "_server_pid", lambda port: 1 if port == tries[0] else started[-1].pid
    )
    proc, port = conftest._start_valkey(tmp_path)
    try:
        assert len(tries) == 2 and port == tries[1] and proc is started[1]
    finally:
        proc.kill()
        proc.wait()
