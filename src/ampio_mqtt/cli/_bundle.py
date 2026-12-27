"""Download the Designer web bundle the M-SERV serves, for the catalogue."""

from __future__ import annotations

import functools
import hashlib
import http.client
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

FETCH_TIMEOUT = 30.0
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_MAX_PAGE_BYTES = 1024 * 1024
_ASSET = re.compile(r"/assets/index-[A-Za-z0-9_-]+\.js(?![A-Za-z0-9_.-])")
_MAX_NAMED_BUNDLES = 3
_MAX_LENGTH_DIGITS = 18


@functools.cache
def _opener() -> urllib.request.OpenerDirector:
    """The download opener, built on the first download and kept.

    It connects to the M-SERV directly and ignores the proxy settings in the
    environment.
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BundleFetchError(Exception):
    """The M-SERV did not serve a Designer bundle."""


@dataclass(frozen=True, slots=True)
class FetchedBundle:
    asset: str
    data: bytes
    sha256: str


def fetch_bundle(
    host: str, *, timeout: float = FETCH_TIMEOUT, max_bytes: int = MAX_BUNDLE_BYTES
) -> FetchedBundle:
    """The bundle that ``http://<host>/`` names, read with no credentials."""
    page = _get(f"http://{host}/", timeout, _MAX_PAGE_BYTES).decode("utf-8", "replace")
    paths = sorted(set(_ASSET.findall(page)))
    if not paths:
        raise BundleFetchError(f"the page at http://{host}/ names no Designer bundle")
    if len(paths) > 1:
        shown = ", ".join(paths[:_MAX_NAMED_BUNDLES])
        if len(paths) > _MAX_NAMED_BUNDLES:
            shown += ", ..."
        raise BundleFetchError(
            f"the page at http://{host}/ names more than one bundle, "
            f"{len(paths)} in all: {shown}"
        )
    data = _get(f"http://{host}{paths[0]}", timeout, max_bytes + 1)
    if len(data) > max_bytes:
        raise BundleFetchError(f"the bundle is larger than {max_bytes} bytes")
    return FetchedBundle(
        asset=paths[0].rsplit("/", 1)[1],
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def _get(url: str, timeout: float, limit: int) -> bytes:
    try:
        with _opener().open(url, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            data = bytes(response.read(limit))
    except urllib.error.HTTPError as err:
        raise BundleFetchError(f"{url} answered HTTP {err.code}") from None
    # http.client can raise ValueError for a Content-Length too long to convert.
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
        ValueError,
    ) as err:
        raise BundleFetchError(f"cannot read {url}: {err}") from None
    # http.client returns a short read without an error when the peer closes
    # before Content-Length bytes arrive, so compare against the declared size.
    declared = _declared_length(length)
    if declared is not None and len(data) < min(declared, limit):
        raise BundleFetchError(f"{url} ended after {len(data)} of {declared} bytes")
    return data


def _declared_length(value: str | None) -> int | None:
    """The Content-Length as an int, or None when it is absent or not a decimal.

    A decimal longer than 18 digits is not a length either.
    """
    if (
        value is None
        or len(value) > _MAX_LENGTH_DIGITS
        or not value.isascii()
        or not value.isdigit()
    ):
        return None
    return int(value)
