"""The Designer bundle fetch against a local HTTP server."""

from __future__ import annotations

import hashlib
import http.server
import socket
import threading
from collections.abc import Iterator

import pytest

from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle, fetch_bundle

_BUNDLE = b"const x={a:1};" * 10


def _server(pages: dict[str, tuple[int, bytes]]) -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, body = pages.get(self.path, (404, b"missing"))
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def m_serv() -> Iterator[str]:
    page = b'<script type="module" crossorigin src="/assets/index-AbC_1.js"></script>'
    yield from _server({"/": (200, page), "/assets/index-AbC_1.js": (200, _BUNDLE)})


def test_the_fetch_reads_the_bundle_the_page_names(m_serv: str) -> None:
    fetched = fetch_bundle(m_serv)
    assert fetched == FetchedBundle(
        asset="index-AbC_1.js", data=_BUNDLE, sha256=hashlib.sha256(_BUNDLE).hexdigest()
    )


@pytest.mark.parametrize(
    ("page", "reason"),
    [
        (b"<html>no script</html>", "names no"),
        (b'src="/assets/index-a.js" src="/assets/index-b.js"', "more than one"),
    ],
)
def test_a_page_must_name_one_bundle(page: bytes, reason: str) -> None:
    for host in _server({"/": (200, page)}):
        with pytest.raises(BundleFetchError, match=reason):
            fetch_bundle(host)


def test_a_page_that_names_one_bundle_twice_is_fine() -> None:
    page = b'src="/assets/index-a.js" href="/assets/index-a.js"'
    for host in _server({"/": (200, page), "/assets/index-a.js": (200, _BUNDLE)}):
        assert fetch_bundle(host).asset == "index-a.js"


def test_an_http_error_is_a_fetch_error() -> None:
    for host in _server({"/": (200, b'src="/assets/index-a.js"')}):
        with pytest.raises(BundleFetchError, match="404"):
            fetch_bundle(host)


def test_a_bundle_over_the_cap_is_refused(m_serv: str) -> None:
    with pytest.raises(BundleFetchError, match="larger"):
        fetch_bundle(m_serv, max_bytes=len(_BUNDLE) - 1)


def test_a_refused_connection_is_a_fetch_error() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(BundleFetchError):
        fetch_bundle(f"127.0.0.1:{port}", timeout=2.0)


def test_a_silent_server_times_out() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        with pytest.raises(BundleFetchError):
            fetch_bundle(f"127.0.0.1:{port}", timeout=0.2)
