"""The test that UTF-8 can write a decoded JSON value."""

from __future__ import annotations

import json


def holds_lone_surrogate(value: object) -> bool:
    """Whether UTF-8 cannot write ``value``'s JSON text, because a key or a
    string in it holds a lone surrogate, as a JSON escape can give."""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False
