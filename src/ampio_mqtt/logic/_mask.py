"""The masked forms the graph writes for sensitive values by default."""

from __future__ import annotations

from collections.abc import Sized

MASKED = "***"


def masked_text(text: str) -> str:
    """A string's masked form, which keeps only its length."""
    return f"{MASKED} ({len(text)} chars)"


def masked_items(items: Sized) -> str:
    """A list's masked form, which keeps only its length."""
    return f"{MASKED} ({len(items)} items)"
