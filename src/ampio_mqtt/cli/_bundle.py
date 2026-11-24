"""Download the Designer web bundle the M-SERV serves, for the catalogue."""

from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

FETCH_TIMEOUT = 30.0
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_MAX_PAGE_BYTES = 1024 * 1024
_ASSET = re.compile(r"/assets/index-[A-Za-z0-9_-]+\.js")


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
        raise BundleFetchError(
            f"the page at http://{host}/ names more than one bundle: {', '.join(paths)}"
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
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return bytes(response.read(limit))
    except urllib.error.HTTPError as err:
        raise BundleFetchError(f"{url} answered HTTP {err.code}") from None
    except (urllib.error.URLError, OSError) as err:
        raise BundleFetchError(f"cannot read {url}: {err}") from None
