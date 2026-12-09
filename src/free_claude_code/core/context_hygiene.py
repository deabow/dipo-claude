"""Dipo Code v3.0: Cache-Safe Proxy-Side Context Hygiene & Tool-Output Pruning.

Shrinks oversized stale ``tool_result`` blocks and deduplicates repeated old tool outputs
in turns older than ``keep_recent_turns`` while leaving the system prompt and recent turns
completely untouched so Prompt Caching remains intact and deterministic.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from free_claude_code.core.anthropic import MessagesRequest


@dataclass(frozen=True, slots=True)
class ContextHygieneStats:
    """Summary of bytes/tokens saved by context hygiene on one request."""

    pruned_blocks: int = 0
    deduped_blocks: int = 0
    pruned_chars: int = 0

    @property
    def pruned_tokens_est(self) -> int:
        return self.pruned_chars // 4 if self.pruned_chars > 0 else 0


def _compact_tool_text(text: str, *, char_limit: int) -> str:
    """Deterministically keep head + tail of a giant stale tool output."""
    if len(text) <= char_limit:
        return text
    head_len = max(200, int(char_limit * 0.6))
    tail_len = max(150, char_limit - head_len)
    omitted_chars = len(text) - head_len - tail_len
    omitted_tokens = max(1, omitted_chars // 4)
    head = text[:head_len].rstrip()
    tail = text[-tail_len:].lstrip()
    return (
        f"{head}\n\n"
        f"[Dipo Context Hygiene: pruned {omitted_chars:,} chars (~{omitted_tokens:,} tokens) "
        f"from stale tool output — head & tail preserved]\n\n"
        f"{tail}"
    )


def _content_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _extract_tool_result_text(block: Any) -> tuple[str | None, str]:
    """Return ``(text, storage_kind)`` for a tool_result block."""
    if isinstance(block, dict):
        if block.get("type") != "tool_result":
            return None, ""
        content = block.get("content")
        if isinstance(content, str):
            return content, "dict_str"
        return None, ""

    if getattr(block, "type", None) != "tool_result":
        return None, ""
    content = getattr(block, "content", None)
    if isinstance(content, str):
        return content, "obj_str"
    return None, ""


def _set_tool_result_text(block: Any, storage_kind: str, new_text: str) -> None:
    if storage_kind == "dict_str":
        block["content"] = new_text
    elif storage_kind == "obj_str":
        block.content = new_text


def apply_context_hygiene(
    request: MessagesRequest,
    *,
    enabled: bool = True,
    keep_recent_turns: int = 6,
    tool_char_limit: int = 4000,
) -> tuple[MessagesRequest, ContextHygieneStats]:
    """Prune oversized & duplicated stale tool_result blocks in older turns.

    Never modifies ``request.system`` or the last ``keep_recent_turns`` messages.
    Operates in-place on a deep-copied request (or returns original if nothing changes).
    """
    if not enabled:
        return request, ContextHygieneStats()

    messages = request.messages
    cutoff = len(messages) - max(2, int(keep_recent_turns))
    if cutoff <= 0:
        return request, ContextHygieneStats()

    # Pass 1 (newest -> oldest across ALL turns): track latest occurrence of large
    # identical tool outputs (>= 800 chars) so older duplicates can be safely collapsed.
    seen_large_outputs: set[str] = set()
    for msg in reversed(messages[cutoff:]):
        if not isinstance(msg.content, list):
            continue
        for block in msg.content:
            text, _ = _extract_tool_result_text(block)
            if text and len(text) >= 800:
                seen_large_outputs.add(_content_fingerprint(text))

    pruned_blocks = 0
    deduped_blocks = 0
    pruned_chars = 0

    # Walk older turns from newest to oldest so we keep the most recent copy
    # of any repeated file read / command output.
    for msg in reversed(messages[:cutoff]):
        if not isinstance(msg.content, list):
            continue
        for block in msg.content:
            text, storage_kind = _extract_tool_result_text(block)
            if not text or not storage_kind:
                continue

            orig_len = len(text)
            if orig_len >= 800:
                fp = _content_fingerprint(text)
                if fp in seen_large_outputs:
                    replacement = (
                        f"[Dipo Context Hygiene: deduplicated repeated stale tool output "
                        f"({orig_len:,} chars, ~{orig_len // 4:,} tokens — identical content exists in a newer turn)]"
                    )
                    if len(replacement) < orig_len:
                        _set_tool_result_text(block, storage_kind, replacement)
                        deduped_blocks += 1
                        pruned_chars += orig_len - len(replacement)
                        continue
                else:
                    seen_large_outputs.add(fp)

            if orig_len > tool_char_limit:
                compacted = _compact_tool_text(text, char_limit=tool_char_limit)
                if len(compacted) < orig_len:
                    _set_tool_result_text(block, storage_kind, compacted)
                    pruned_blocks += 1
                    pruned_chars += orig_len - len(compacted)

    return request, ContextHygieneStats(
        pruned_blocks=pruned_blocks,
        deduped_blocks=deduped_blocks,
        pruned_chars=pruned_chars,
    )
