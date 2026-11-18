"""Mistral prompt-cache affinity headers.

Mistral's official CLI (mistral-vibe) enables prompt caching by sending the
conversation session id as the ``x-affinity`` HTTP header on every request
(``vibe/core/agent_loop/_loop.py`` in mistralai/mistral-vibe; mirrored by
zed-industries/zed#48584). The header is not part of Mistral's public API
contract, so this module mirrors the official client behavior rather than a
documented request field.
"""

from collections.abc import Mapping

from free_claude_code.core.cache_affinity import (
    SESSION_AFFINITY_HEADER_NAMES,
    extract_cache_affinity_key,
)

MISTRAL_AFFINITY_HEADER = "x-affinity"

# Ordered by specificity: the first non-empty header wins.
MISTRAL_SESSION_HEADER_NAMES: tuple[str, ...] = SESSION_AFFINITY_HEADER_NAMES


def extract_mistral_affinity_key(headers: Mapping[str, str]) -> str | None:
    """Return the first non-empty session header value, case-insensitive."""
    return extract_cache_affinity_key(headers)


def mistral_affinity_headers(
    request_headers: Mapping[str, str] | None,
) -> dict[str, str]:
    """Return upstream headers carrying the Mistral cache-affinity session id.

    Only the affinity header is forwarded; other client headers (credentials,
    user-agent) must never leak upstream through this path.
    """
    if not request_headers:
        return {}
    key = extract_mistral_affinity_key(request_headers)
    if key is None:
        return {}
    return {MISTRAL_AFFINITY_HEADER: key}
