"""Session-affinity and prompt-cache key extraction from inbound HTTP headers."""

from collections.abc import Mapping
from typing import Any

# Ordered by specificity: the first non-empty header wins.
SESSION_AFFINITY_HEADER_NAMES: tuple[str, ...] = (
    "x-opencode-session",
    "anthropic-session-id",
    "x-anthropic-session-id",
    "claude-session-id",
    "x-claude-session-id",
    "x-claude-code-session-id",
    "session-id",
    "x-session-id",
    "session_id",
    "x-grok-session-id",
    "x-meta-ai-gateway-session-id",
    "x-tbh-session-id",
    # Launch identity is less specific than a conversation session.
    "x-fcc-launch-id",
)


def extract_cache_affinity_key(
    headers: Mapping[str, str] | None,
) -> str | None:
    """Return the first non-empty session header value, case-insensitive."""
    if not headers:
        return None
    lowered = {
        str(name).lower(): value
        for name, value in headers.items()
        if isinstance(value, str)
    }
    for name in SESSION_AFFINITY_HEADER_NAMES:
        value = lowered.get(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def inject_prompt_cache_key(
    body: dict[str, Any],
    headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Inject ``prompt_cache_key`` into ``body`` when a session header is present."""
    if "prompt_cache_key" in body:
        return body
    key = extract_cache_affinity_key(headers)
    if key is not None:
        body["prompt_cache_key"] = key
    return body

