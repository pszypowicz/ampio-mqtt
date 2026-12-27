"""The Designer bundle fetch against a local HTTP server."""

from __future__ import annotations

import hashlib
import http.server
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from ampio_mqtt.cli import _bundle
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle, fetch_bundle

_BUNDLE = b"const x={a:1};" * 10


@contextmanager
def _serve(handler: type[http.server.BaseHTTPRequestHandler]) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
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

    with _serve(Handler) as host:
        yield host


@contextmanager
def _raw(reply: bytes) -> Iterator[str]:
    """A server that reads one request, sends ``reply`` as-is, and closes."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def answer() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(reply)

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        try:
            yield f"127.0.0.1:{port}"
        finally:
            thread.join(timeout=5)


@pytest.fixture
def m_serv() -> Iterator[str]:
    page = b'<script type="module" crossorigin src="/assets/index-AbC_1.js"></script>'
    with _server({"/": (200, page), "/assets/index-AbC_1.js": (200, _BUNDLE)}) as host:
        yield host


def test_the_fetch_reads_the_bundle_the_page_names(m_serv: str) -> None:
    fetched = fetch_bundle(m_serv)
    assert fetched == FetchedBundle(
        asset="index-AbC_1.js", data=_BUNDLE, sha256=hashlib.sha256(_BUNDLE).hexdigest()
    )


def test_the_fetch_ignores_a_proxy_in_the_environment(
    m_serv: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        unused = probe.getsockname()[1]
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{unused}")
    assert fetch_bundle(m_serv, timeout=2.0).data == _BUNDLE


@pytest.mark.parametrize(
    ("page", "reason"),
    [
        (b"<html>no script</html>", "names no"),
        (b'src="/assets/index-a.js" src="/assets/index-b.js"', "more than one"),
        (b'src="/assets/index-a.json"', "names no"),
    ],
)
def test_a_page_must_name_one_bundle(page: bytes, reason: str) -> None:
    with (
        _server({"/": (200, page)}) as host,
        pytest.raises(BundleFetchError, match=reason),
    ):
        fetch_bundle(host)


def test_a_page_past_the_one_mib_cap_is_not_read() -> None:
    page = b"x" * (1024 * 1024) + b'<script src="/assets/index-a.js"></script>'
    with (
        _server({"/": (200, page)}) as host,
        pytest.raises(BundleFetchError, match="names no"),
    ):
        fetch_bundle(host)


def test_the_multiple_bundle_message_names_at_most_three_paths() -> None:
    names = "".join(f'src="/assets/index-{c}.js" ' for c in "abcde")
    with (
        _server({"/": (200, names.encode())}) as host,
        pytest.raises(BundleFetchError) as info,
    ):
        fetch_bundle(host)
    message = str(info.value)
    assert "more than one" in message
    assert "5 in all" in message
    assert "/assets/index-c.js, ..." in message
    assert "index-d" not in message


def test_a_page_that_names_one_bundle_twice_is_fine() -> None:
    page = b'src="/assets/index-a.js" href="/assets/index-a.js"'
    with _server({"/": (200, page), "/assets/index-a.js": (200, _BUNDLE)}) as host:
        assert fetch_bundle(host).asset == "index-a.js"


def test_an_http_error_is_a_fetch_error() -> None:
    with (
        _server({"/": (200, b'src="/assets/index-a.js"')}) as host,
        pytest.raises(BundleFetchError, match="404"),
    ):
        fetch_bundle(host)


def test_a_bundle_over_the_cap_is_refused(m_serv: str) -> None:
    with pytest.raises(BundleFetchError, match="larger"):
        fetch_bundle(m_serv, max_bytes=len(_BUNDLE) - 1)


@pytest.mark.parametrize("length", ["1000", "9" * 18], ids=["1000", "18 digits"])
def test_a_bundle_cut_short_of_its_declared_length_is_refused(length: str) -> None:
    class Cut(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/":
                body = b'src="/assets/index-a.js"'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Length", length)
            self.end_headers()
            self.wfile.write(b"0123456789")

        def log_message(self, format: str, *args: object) -> None:
            return

    with _serve(Cut) as host, pytest.raises(BundleFetchError, match="ended after"):
        fetch_bundle(host)


@pytest.mark.parametrize("length", ["abc", "9" * 19], ids=["letters", "19 digits"])
def test_an_unreadable_content_length_reads_by_the_cap(length: str) -> None:
    class Odd(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'src="/assets/index-a.js"' if self.path == "/" else _BUNDLE
            self.send_response(200)
            self.send_header("Content-Length", length)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    with _serve(Odd) as host:
        assert fetch_bundle(host).data == _BUNDLE


def test_a_content_length_that_cannot_be_converted_is_a_fetch_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Refusing:
        def open(self, url: str, timeout: float) -> object:
            raise ValueError("Exceeds the limit for integer string conversion")

    monkeypatch.setattr(_bundle, "_opener", Refusing)
    with pytest.raises(BundleFetchError, match=r"cannot read http://host/: Exceeds"):
        fetch_bundle("host")


def test_a_malformed_status_line_is_a_fetch_error() -> None:
    with _raw(b"NOT HTTP\r\n\r\n") as host, pytest.raises(BundleFetchError):
        fetch_bundle(host)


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
