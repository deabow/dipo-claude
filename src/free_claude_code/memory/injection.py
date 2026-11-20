"""Cache-stable session memory pinning and <long_term_memory> system prompt injection."""

import re
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

from free_claude_code.core.anthropic.models import (
    ContentBlockText,
    Message,
    MessagesRequest,
    SystemContent,
)
from free_claude_code.core.cache_affinity import extract_cache_affinity_key
from free_claude_code.core.token_estimation import estimate_text_tokens

from .models import MemoryRecord
from .store import MemoryStore, normalize_project_scope

_WORKING_DIR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Working directory:\s*([^\r\n<]+)", re.IGNORECASE),
    re.compile(r"Current working directory:\s*([^\r\n<]+)", re.IGNORECASE),
    re.compile(r"cwd:\s*([^\r\n<]+)", re.IGNORECASE),
    re.compile(r"workspace:\s*([^\r\n<]+)", re.IGNORECASE),
)

_LONG_TERM_MEMORY_OPEN = "<long_term_memory>"
_LONG_TERM_MEMORY_CLOSE = "</long_term_memory>"


def extract_project_scope(
    request: MessagesRequest,
    headers: Mapping[str, str] | None = None,
) -> str:
    """Extract the current project working directory from headers, metadata, or system prompt."""
    if headers:
        lowered = {
            str(k).lower(): v for k, v in headers.items() if isinstance(v, str)
        }
        for header_name in (
            "x-claude-code-cwd",
            "x-fcc-project-scope",
            "x-project-path",
            "x-workspace-root",
        ):
            val = lowered.get(header_name)
            if val and val.strip():
                return normalize_project_scope(val)

    if isinstance(request.metadata, Mapping):
        for meta_key in ("cwd", "project_scope", "project_path", "workspace"):
            val = request.metadata.get(meta_key)
            if isinstance(val, str) and val.strip():
                return normalize_project_scope(val)

    system_text = _extract_system_text(request.system)
    for pattern in _WORKING_DIR_PATTERNS:
        match = pattern.search(system_text)
        if match:
            candidate = match.group(1).strip()
            if candidate:
                return normalize_project_scope(candidate)

    for msg in request.messages[:2]:
        text = extract_message_text(msg)
        for pattern in _WORKING_DIR_PATTERNS:
            match = pattern.search(text)
            if match:
                candidate = match.group(1).strip()
                if candidate:
                    return normalize_project_scope(candidate)

    return ""


def _extract_system_text(system: str | Sequence[SystemContent | Any] | None) -> str:
    if isinstance(system, str):
        return system
    if isinstance(system, Sequence):
        parts: list[str] = []
        for block in system:
            if isinstance(block, SystemContent):
                parts.append(block.text)
            elif isinstance(block, Mapping) and isinstance(block.get("text"), str):
                parts.append(str(block["text"]))
            elif hasattr(block, "text") and isinstance(block.text, str):
                parts.append(block.text)
        return "\n".join(parts)
    return ""


def extract_message_text(message: Message | Any) -> str:
    """Extract plain text from a Message object or dict."""
    content = (
        message.get("content")
        if isinstance(message, Mapping)
        else getattr(message, "content", None)
    )
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence):
        parts: list[str] = []
        for block in content:
            if isinstance(block, ContentBlockText):
                parts.append(block.text)
            elif isinstance(block, Mapping) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif getattr(block, "type", None) == "text":
                text = getattr(block, "text", None)
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""


def extract_latest_user_text(request: MessagesRequest) -> str:
    """Return the text of the last user turn in the conversation."""
    for message in reversed(request.messages):
        if message.role == "user":
            text = extract_message_text(message).strip()
            if text:
                return text
    return ""


DEFAULT_MEMORY_MAX_TOKENS = 1200


def _xml_safe_text(text: str) -> str:
    """XML-escape memory text so stored content can never break out of <long_term_memory>."""
    return xml_escape(text)


def format_long_term_memory_block(
    memories: Sequence[MemoryRecord],
    *,
    max_tokens: int = DEFAULT_MEMORY_MAX_TOKENS,
) -> str:
    """Format retrieved memories into an XML-escaped, token-budgeted <long_term_memory> block."""
    if not memories:
        return ""

    budget = max(64, int(max_tokens))
    global_items = [m for m in memories if m.kind == "global"]
    project_items = [m for m in memories if m.kind == "project"]
    session_items = [m for m in memories if m.kind == "session"]

    sections: list[tuple[str, str, list[str]]] = []
    if global_items:
        sections.append(
            (
                "  <global_preferences>",
                "  </global_preferences>",
                [
                    f"    - [{_xml_safe_text(item.category)}] {_xml_safe_text(item.content)}"
                    for item in global_items
                ],
            )
        )
    if project_items:
        scope_attr = project_items[0].project_scope
        header = (
            f"  <project_context scope={xml_quoteattr(scope_attr)}>"
            if scope_attr
            else "  <project_context>"
        )
        sections.append(
            (
                header,
                "  </project_context>",
                [
                    f"    - [{_xml_safe_text(item.category)}] {_xml_safe_text(item.content)}"
                    for item in project_items
                ],
            )
        )
    if session_items:
        sections.append(
            (
                "  <recent_session_summaries>",
                "  </recent_session_summaries>",
                [f"    - {_xml_safe_text(item.content)}" for item in session_items],
            )
        )

    base_tokens = estimate_text_tokens(f"{_LONG_TERM_MEMORY_OPEN}\n{_LONG_TERM_MEMORY_CLOSE}")
    used_tokens = base_tokens
    lines: list[str] = [_LONG_TERM_MEMORY_OPEN]
    included_any = False

    for open_tag, close_tag, item_lines in sections:
        tag_tokens = estimate_text_tokens(f"{open_tag}\n{close_tag}")
        kept: list[str] = []
        section_tokens = tag_tokens
        for line in item_lines:
            line_tokens = estimate_text_tokens(line)
            if used_tokens + section_tokens + line_tokens <= budget:
                kept.append(line)
                section_tokens += line_tokens
            elif not included_any and not kept:
                # Fit a truncated snippet of the very first entry if it exceeds budget alone.
                remaining_tokens = max(16, budget - used_tokens - section_tokens)
                max_chars = remaining_tokens * 3
                if len(line) > max_chars:
                    line = line[: max(24, max_chars - 3)].rstrip() + "..."
                kept.append(line)
                section_tokens += estimate_text_tokens(line)
                break
            else:
                break
        if kept:
            lines.append(open_tag)
            lines.extend(kept)
            lines.append(close_tag)
            used_tokens += section_tokens
            included_any = True

    if not included_any:
        return ""

    lines.append(_LONG_TERM_MEMORY_CLOSE)
    return "\n".join(lines)


class SessionMemoryCache:
    """Pin injected <long_term_memory> per session so mid-session turns never bust KV cache."""

    def __init__(self, max_sessions: int = 512) -> None:
        self._max_sessions = max_sessions
        self._lock = threading.RLock()
        self._pinned: OrderedDict[str, str] = OrderedDict()

    def get_pinned(self, session_key: str) -> str | None:
        with self._lock:
            if session_key not in self._pinned:
                return None
            self._pinned.move_to_end(session_key)
            return self._pinned[session_key]

    def pin(self, session_key: str, memory_block: str) -> None:
        with self._lock:
            self._pinned[session_key] = memory_block
            self._pinned.move_to_end(session_key)
            while len(self._pinned) > self._max_sessions:
                self._pinned.popitem(last=False)

    def invalidate(self, session_key: str | None = None) -> None:
        """Invalidate one session's pinned memory block or all sessions (e.g. after /remember)."""
        with self._lock:
            if session_key is None:
                self._pinned.clear()
            else:
                self._pinned.pop(session_key, None)


_DEFAULT_SESSION_CACHE = SessionMemoryCache()


def get_default_session_memory_cache() -> SessionMemoryCache:
    return _DEFAULT_SESSION_CACHE


def _is_new_session_turn(request: MessagesRequest) -> bool:
    """Return True when the request represents the start of a session (<= 1 user turn)."""
    user_turns = sum(1 for msg in request.messages if msg.role == "user")
    assistant_turns = sum(1 for msg in request.messages if msg.role == "assistant")
    return user_turns <= 1 and assistant_turns == 0


def resolve_session_memory_block(
    request: MessagesRequest,
    *,
    store: MemoryStore,
    session_cache: SessionMemoryCache | None = None,
    request_headers: Mapping[str, str] | None = None,
    max_tokens: int = DEFAULT_MEMORY_MAX_TOKENS,
) -> str:
    """Resolve the <long_term_memory> block for a request, maintaining cache stability."""
    cache = session_cache or _DEFAULT_SESSION_CACHE
    session_key = extract_cache_affinity_key(request_headers)

    if session_key:
        pinned = cache.get_pinned(session_key)
        if pinned is not None:
            return pinned

    project_scope = extract_project_scope(request, request_headers)
    first_user_text = ""
    for msg in request.messages:
        if msg.role == "user":
            first_user_text = extract_message_text(msg)
            break

    memories = store.search_relevant_memories(
        project_scope=project_scope,
        query=first_user_text,
    )
    block = format_long_term_memory_block(memories, max_tokens=max_tokens)
    if session_key:
        cache.pin(session_key, block)
    return block


def inject_memory_into_system(
    system: str | list[SystemContent] | None,
    memory_block: str,
) -> str | list[SystemContent] | None:
    """Inject `<long_term_memory>` into the static prefix of `system` while preserving `cache_control`.

    - If `system` already contains `<long_term_memory>`, returns `system` unchanged.
    - If `system` is `None`, returns a single `[SystemContent(type="text", text=memory_block, cache_control={"type": "ephemeral"})]`.
    - If `system` is a `str`, prepends `memory_block` separated by `\\n\\n`.
    - If `system` is a `list[SystemContent]`:
      - If the first block has `cache_control`, merges `memory_block` into the last cached prefix block (or first block) so the existing `cache_control` breakpoint count (Anthropic max 4 breakpoints) and cache boundary remain valid.
      - Otherwise inserts a dedicated `SystemContent` block with `cache_control={"type": "ephemeral"}` at the static prefix.
    """
    if not memory_block or not memory_block.strip():
        return system

    existing_text = _extract_system_text(system)
    if _LONG_TERM_MEMORY_OPEN in existing_text:
        return system

    if system is None:
        return [
            SystemContent.model_validate(
                {
                    "type": "text",
                    "text": memory_block,
                    "cache_control": {"type": "ephemeral"},
                }
            )
        ]

    if isinstance(system, str):
        if not system.strip():
            return memory_block
        return f"{memory_block}\n\n{system}"

    if isinstance(system, list):
        if not system:
            return [
                SystemContent.model_validate(
                    {
                        "type": "text",
                        "text": memory_block,
                        "cache_control": {"type": "ephemeral"},
                    }
                )
            ]

        cloned = [block.model_copy(deep=True) for block in system]
        # Find the last block in the system prompt that carries cache_control
        cached_indices = [
            idx
            for idx, blk in enumerate(cloned)
            if isinstance(getattr(blk, "cache_control", None), Mapping)
            or (
                isinstance(blk.model_extra, dict)
                and isinstance(blk.model_extra.get("cache_control"), Mapping)
            )
        ]
        if cached_indices:
            target_idx = cached_indices[-1]
            target_block = cloned[target_idx]
            merged_text = (
                f"{target_block.text}\n\n{memory_block}"
                if target_block.text.strip()
                else memory_block
            )
            cloned[target_idx] = target_block.model_copy(update={"text": merged_text})
            return cloned

        memory_sys_block = SystemContent.model_validate(
            {
                "type": "text",
                "text": memory_block,
                "cache_control": {"type": "ephemeral"},
            }
        )
        return [memory_sys_block, *cloned]

    return system


def inject_memory_into_request(
    request: MessagesRequest,
    *,
    store: MemoryStore,
    session_cache: SessionMemoryCache | None = None,
    request_headers: Mapping[str, str] | None = None,
    max_tokens: int = DEFAULT_MEMORY_MAX_TOKENS,
) -> MessagesRequest:
    """Return a copy of `request` with relevant long-term memories injected into `system`."""
    memory_block = resolve_session_memory_block(
        request,
        store=store,
        session_cache=session_cache,
        request_headers=request_headers,
        max_tokens=max_tokens,
    )
    if not memory_block:
        return request
    updated_system = inject_memory_into_system(request.system, memory_block)
    if updated_system is request.system:
        return request
    return request.model_copy(update={"system": updated_system})


def _inject_memory_into_raw_system(system: Any, memory_block: str) -> Any:
    """Inject `<long_term_memory>` into a raw JSON `system` value preserving cache_control."""
    if not memory_block or not memory_block.strip():
        return system
    existing_text = _extract_system_text(system)
    if _LONG_TERM_MEMORY_OPEN in existing_text:
        return system
    if system is None:
        return [
            {
                "type": "text",
                "text": memory_block,
                "cache_control": {"type": "ephemeral"},
            }
        ]
    if isinstance(system, str):
        return f"{memory_block}\n\n{system}" if system.strip() else memory_block
    if isinstance(system, list):
        if not system:
            return [
                {
                    "type": "text",
                    "text": memory_block,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        cloned = [
            dict(item) if isinstance(item, Mapping) else item for item in system
        ]
        cached_indices = [
            idx
            for idx, blk in enumerate(cloned)
            if isinstance(blk, Mapping) and isinstance(blk.get("cache_control"), Mapping)
        ]
        if cached_indices:
            target_idx = cached_indices[-1]
            target_blk = dict(cloned[target_idx])
            existing = str(target_blk.get("text") or "")
            target_blk["text"] = (
                f"{existing}\n\n{memory_block}" if existing.strip() else memory_block
            )
            cloned[target_idx] = target_blk
            return cloned
        return [
            {
                "type": "text",
                "text": memory_block,
                "cache_control": {"type": "ephemeral"},
            },
            *cloned,
        ]
    return system


def inject_memory_into_native_body(
    body: Mapping[str, Any],
    *,
    store: MemoryStore,
    session_cache: SessionMemoryCache | None = None,
    request_headers: Mapping[str, str] | None = None,
    max_tokens: int = DEFAULT_MEMORY_MAX_TOKENS,
) -> dict[str, Any]:
    """Inject `<long_term_memory>` into a raw NativeMessagesRequest JSON payload."""
    from free_claude_code.core.anthropic.models import normalize_inline_system_messages

    normalized = normalize_inline_system_messages(dict(body))
    if not isinstance(normalized, Mapping):
        return dict(body)
    try:
        parsed_req = MessagesRequest.model_validate(normalized)
    except Exception:
        return dict(body)
    memory_block = resolve_session_memory_block(
        parsed_req,
        store=store,
        session_cache=session_cache,
        request_headers=request_headers,
        max_tokens=max_tokens,
    )
    if not memory_block:
        return dict(body)
    result = dict(body)
    updated_system = _inject_memory_into_raw_system(result.get("system"), memory_block)
    if updated_system is not result.get("system"):
        result["system"] = updated_system
    return result

