"""Cache-stable session memory pinning and <long_term_memory> system prompt injection."""

import re
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any

from free_claude_code.core.anthropic.models import (
    ContentBlockText,
    Message,
    MessagesRequest,
    SystemContent,
)
from free_claude_code.core.cache_affinity import extract_cache_affinity_key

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


def format_long_term_memory_block(memories: Sequence[MemoryRecord]) -> str:
    """Format retrieved memories into a structured <long_term_memory> XML block."""
    if not memories:
        return ""

    global_items = [m for m in memories if m.kind == "global"]
    project_items = [m for m in memories if m.kind == "project"]
    session_items = [m for m in memories if m.kind == "session"]

    lines: list[str] = [_LONG_TERM_MEMORY_OPEN]
    if global_items:
        lines.append("  <global_preferences>")
        for item in global_items:
            lines.append(f"    - [{item.category}] {item.content}")
        lines.append("  </global_preferences>")
    if project_items:
        scope_attr = project_items[0].project_scope
        header = (
            f'  <project_context scope="{scope_attr}">'
            if scope_attr
            else "  <project_context>"
        )
        lines.append(header)
        for item in project_items:
            lines.append(f"    - [{item.category}] {item.content}")
        lines.append("  </project_context>")
    if session_items:
        lines.append("  <recent_session_summaries>")
        for item in session_items:
            lines.append(f"    - {item.content}")
        lines.append("  </recent_session_summaries>")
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
    block = format_long_term_memory_block(memories)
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
) -> MessagesRequest:
    """Return a copy of `request` with relevant long-term memories injected into `system`."""
    memory_block = resolve_session_memory_block(
        request,
        store=store,
        session_cache=session_cache,
        request_headers=request_headers,
    )
    if not memory_block:
        return request
    updated_system = inject_memory_into_system(request.system, memory_block)
    if updated_system is request.system:
        return request
    return request.model_copy(update={"system": updated_system})

