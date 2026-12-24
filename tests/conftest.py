"""Suite-wide helpers.

Says which child containment this run exercises (#2); this session's own scratch bus, and
a guard on the pytest process (#252); local HTTP stubs (#35, #39); a PDF of many lines and
blank pages (#253).
"""

import ctypes
import io
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from processor._contain import REQUIRED_ABI, landlock_abi, strongest_available

SHARED_PORT = 6379
# <linux/prctl.h>
_PR_GET_DUMPABLE, _PR_SET_DUMPABLE = 3, 4
_libc = ctypes.CDLL(None)


def _private_bus() -> bool:
    """Whether this session starts its own server.

    CI doesn't: its service container is the broker's pinned engine, and one runner runs
    one suite. Nor does a machine with no ``valkey-server`` to start.
    """
    return not os.environ.get("CI") and shutil.which("valkey-server") is not None


def pytest_report_header() -> list[str]:
    """The child containment and the scratch bus this run uses.

    ``required`` runs every child contained; ``off`` skips the containment tests.
    """
    abi, mode = landlock_abi(), strongest_available()
    if mode == "required":
        containment = f"required (Landlock ABI {abi})"
    else:
        containment = (
            f"off (Landlock ABI {abi} < {REQUIRED_ABI}, or no seccomp table "
            "for this arch): the containment tests are skipped"
        )
    bus = "this session's own valkey-server" if _private_bus() else f"localhost:{SHARED_PORT}"
    return [f"child containment: {containment}", f"scratch bus: {bus}"]


@pytest.fixture(autouse=True)
def _pytest_stays_dumpable():
    """Fail the test that leaves this process undumpable, and put the flag back (#252).

    ``processor run`` sets it for good, on its own process: here, on pytest's. Then a
    child of ours can't read ``/proc/<pid>/environ``, and a later test's control fails.
    """
    yield
    if _libc.prctl(_PR_GET_DUMPABLE, 0, 0, 0, 0) != 1:
        _libc.prctl(_PR_SET_DUMPABLE, 1, 0, 0, 0)
        pytest.fail("this test left the pytest process undumpable: patch make_undumpable")


class ScratchBus(NamedTuple):
    """The scratch server this session's tests use."""

    port: int
    private: bool

    def url(self, db: int, *, auth: str = "", host: str = "localhost") -> str:
        """Its URL for ``db``; ``auth`` is ``user:password``."""
        return f"redis://{auth}{'@' if auth else ''}{host}:{self.port}/{db}"


def _server_pid(port: int) -> int | None:
    """The pid of the server answering on ``port``; None for no answer, or not a server's."""
    # No retry of the client's own: _start_valkey polls.
    with Redis(port=port, socket_timeout=1, retry=Retry(NoBackoff(), 0)) as client:
        try:
            return client.info("server")["process_id"]
        except RedisError:
            return None


def _start_valkey(workdir: Path) -> tuple[subprocess.Popen, int]:
    """A ``valkey-server`` of our own on a free port, in memory only.

    Another process can take the port between the probe and the server's bind. Ours then
    exits, and whoever answers there isn't ours: hence the pid check, and another try.
    """
    log = workdir / "valkey.log"
    for _attempt in range(5):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with log.open("ab") as out:
            # pdeathsig: a killed pytest runs no teardown, and must leave no server.
            proc = subprocess.Popen(
                ["setpriv", "--pdeathsig", "KILL", "valkey-server", "--port", str(port),
                 "--bind", "127.0.0.1", "--save", "", "--dir", str(workdir)],
                stdout=out, stderr=subprocess.STDOUT,
            )  # fmt: skip
        deadline = time.monotonic() + 30
        while proc.poll() is None and time.monotonic() < deadline:
            if _server_pid(port) == proc.pid:
                return proc, port
            time.sleep(0.02)
        proc.kill()
        proc.wait()
    raise RuntimeError(f"no private valkey-server came up:\n{log.read_text()[-2000:]}")


@pytest.fixture(scope="session")
def scratch_bus(tmp_path_factory: pytest.TempPathFactory):
    """The scratch bus, shared with no other suite, smoke run or deploy (#252).

    A database number wouldn't do: ``ACL LOG``, the ACL users and ``maxmemory`` belong to
    the whole server. Never a skip: without a server the bus contract goes untested.
    """
    if not _private_bus():
        if _server_pid(SHARED_PORT) is None:
            pytest.fail(f"no server on localhost:{SHARED_PORT}, and this session starts none")
        yield ScratchBus(SHARED_PORT, private=False)
        return
    proc, port = _start_valkey(tmp_path_factory.mktemp("valkey"))
    yield ScratchBus(port, private=True)
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class HttpStub:
    """A local HTTP server answering from ``routes``; records every request it gets.

    Stands in for GitHub's REST API and for Status (#35): tests never reach either.
    """

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], tuple[int, bytes, float]] = {}
        self.requests: list[dict] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                stub.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": self.rfile.read(length) if length else b"",
                    }
                )
                code, body, delay = stub.routes.get(
                    (self.command, self.path), (404, b'{"message": "unrouted"}', 0.0)
                )
                time.sleep(delay)
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    # The client gave up first: what the timeout tests provoke. Left
                    # to socketserver, its traceback reached stderr during a later
                    # test and broke that test's JSON log parsing (#35 CR 6).
                    pass

            do_GET = do_POST = _answer

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # Joined at close, so no answer still sleeping outlives its test (CR 6).
        self.server.daemon_threads = False
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()

    def route(
        self, method: str, path: str, code: int = 200, body: object = None, delay: float = 0.0
    ) -> None:
        """Answer ``method path`` (query string included) with ``code`` and ``body``."""
        if isinstance(body, bytes):
            raw = body
        else:
            raw = json.dumps({} if body is None else body).encode()
        self.routes[(method, path)] = (code, raw, delay)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def http_stub():
    """A fresh :class:`HttpStub`, shut down after the test."""
    stub = HttpStub()
    yield stub
    stub.close()


@pytest.fixture
def http_stub_2():
    """A second :class:`HttpStub`, for a test that needs GitHub and Status both."""
    stub = HttpStub()
    yield stub
    stub.close()


@pytest.fixture
def hung_status():
    """A Status that takes the connection and never answers (#39): no thread to join.

    The kernel completes the handshake from the listen backlog, so a client connects
    and then waits on its read, as on a Status that hangs.
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    yield f"http://127.0.0.1:{server.getsockname()[1]}"
    server.close()


class PagedPdf(NamedTuple):
    """A PDF, and the text each of its pages should give."""

    raw: bytes
    pages: list[str]


@pytest.fixture
def paged_pdf() -> PagedPdf:
    """Five pages: two of several lines, with a blank one first, between them and last (#253).

    ``minutes.pdf`` can't show a page's own line breaks leaking: it has one line a page.
    """
    pages = [
        [],
        ["Health Committee", "HB 1234, public hearing", "SB 5678, executive session"],
        [],
        ["Testimony", "Adjourned at 10:15 AM."],
        [],
    ]
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    writer = PdfWriter()
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        if lines:
            content = DecodedStreamObject()
            shown = " T* ".join(f"({line}) Tj" for line in lines)
            content.set_data(f"BT /F1 12 Tf 14 TL 72 720 Td {shown} ET".encode())
            page[NameObject("/Contents")] = writer._add_object(content)
            page[NameObject("/Resources")] = resources
    body = io.BytesIO()
    writer.write(body)
    return PagedPdf(body.getvalue(), [" ".join(lines) for lines in pages])
