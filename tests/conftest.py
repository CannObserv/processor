"""Suite-wide helpers.

Says which child containment this run exercises (#2); local HTTP stubs (#35, #39); a PDF
of many lines and blank pages (#253).
"""

import io
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from processor._contain import REQUIRED_ABI, landlock_abi, strongest_available


def pytest_report_header() -> str:
    """``required`` runs every child contained; ``off`` skips the containment tests."""
    abi, mode = landlock_abi(), strongest_available()
    if mode == "required":
        return f"child containment: required (Landlock ABI {abi})"
    return (
        f"child containment: off (Landlock ABI {abi} < {REQUIRED_ABI}, or no seccomp table "
        "for this arch): the containment tests are skipped"
    )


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
