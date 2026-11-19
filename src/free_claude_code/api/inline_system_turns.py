"""Normalize inline role=='system' turns inside Messages ``messages`` into top-level ``system``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from free_claude_code.core.anthropic.models import normalize_inline_system_messages

MID_CONVERSATION_SYSTEM_NOT_SUPPORTED = "mid_conversation_system_not_supported"


def reject_inline_system_turns(
    body: Mapping[str, object] | dict[str, Any],
    headers: Mapping[str, str] | None = None,
) -> None:
    """Hoist any inline ``role == "system"`` messages from ``messages`` into ``system`` in-place.

    Claude Code 2.1.318+ sends mid-conversation ``{"role": "system", ...}`` entries
    inside ``messages``. Normalizing them into top-level ``system`` blocks preserves
    their text and ``cache_control`` metadata without triggering HTTP 400 errors.
    """
    del headers
    normalize_inline_system_messages(body)
