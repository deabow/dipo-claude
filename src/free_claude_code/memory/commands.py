"""Slash-command interceptors (/remember, /forget, /memories) for proxy memory management."""

import re
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass

from free_claude_code.core.anthropic.models import MessagesRequest
from free_claude_code.core.anthropic.streaming import format_sse_event
from free_claude_code.core.cache_affinity import extract_cache_affinity_key
from free_claude_code.core.stream_output import StreamOutput

from .injection import (
    SessionMemoryCache,
    extract_latest_user_text,
    extract_project_scope,
    get_default_session_memory_cache,
)
from .models import MemoryKind
from .store import MemoryStore

_COMMAND_PREFIX_RE = re.compile(
    r"^\s*/(?P<cmd>remember|forget|memories)(?:\s+(?P<arg>.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_SYSTEM_REMINDER_STRIP_RE = re.compile(
    r"<system-reminder>.*?</system-reminder>",
    re.DOTALL | re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class MemoryCommandResult:
    command: str
    response_text: str
    mutated: bool = False


def _clean_user_prompt(text: str) -> str:
    """Strip Claude Code <system-reminder> blocks to inspect the raw user command."""
    cleaned = _SYSTEM_REMINDER_STRIP_RE.sub("", text).strip()
    return cleaned


def parse_memory_command(text: str) -> tuple[str, str] | None:
    """Parse `/remember`, `/forget`, or `/memories` from a user prompt."""
    cleaned = _clean_user_prompt(text)
    if not cleaned.startswith("/"):
        return None
    match = _COMMAND_PREFIX_RE.match(cleaned)
    if match is None:
        return None
    cmd = match.group("cmd").lower()
    arg = (match.group("arg") or "").strip()
    return cmd, arg


def _parse_remember_arguments(
    raw_arg: str,
    default_project_scope: str,
) -> tuple[MemoryKind, str, str, str]:
    """Parse optional scope/category flags from `/remember` argument text.

    Supported prefixes:
    - `/remember --global ...` or `/remember [global] ...`
    - `/remember --project ...` or `/remember [project] ...`
    - `/remember --session ...` or `/remember [session] ...`
    - `/remember --category=<cat> ...`
    """
    text = raw_arg.strip()
    kind: MemoryKind = "project" if default_project_scope else "global"
    category = "user_note"

    while text:
        if text.lower().startswith("--global"):
            kind = "global"
            text = text[len("--global") :].strip()
            continue
        if text.lower().startswith("[global]"):
            kind = "global"
            text = text[len("[global]") :].strip()
            continue
        if text.lower().startswith("global:"):
            kind = "global"
            text = text[len("global:") :].strip()
            continue
        if text.lower().startswith("--project"):
            kind = "project"
            text = text[len("--project") :].strip()
            continue
        if text.lower().startswith("[project]"):
            kind = "project"
            text = text[len("[project]") :].strip()
            continue
        if text.lower().startswith("project:"):
            kind = "project"
            text = text[len("project:") :].strip()
            continue
        if text.lower().startswith("--session"):
            kind = "session"
            category = "session_summary"
            text = text[len("--session") :].strip()
            continue
        if text.lower().startswith("--category="):
            token, _, rest = text.partition(" ")
            cat_val = token.partition("=")[2].strip()
            if cat_val:
                category = cat_val
            text = rest.strip()
            continue
        break

    scope = default_project_scope if kind in {"project", "session"} else ""
    return kind, scope, category, text


def execute_memory_command(
    request: MessagesRequest,
    *,
    store: MemoryStore,
    session_cache: SessionMemoryCache | None = None,
    request_headers: Mapping[str, str] | None = None,
) -> MemoryCommandResult | None:
    """Execute `/remember`, `/forget`, or `/memories` if present on the latest user turn."""
    if not request.messages or request.messages[-1].role != "user":
        return None

    user_text = extract_latest_user_text(request)
    parsed = parse_memory_command(user_text)
    if parsed is None:
        return None

    cmd, arg = parsed
    cache = session_cache or get_default_session_memory_cache()
    session_id = extract_cache_affinity_key(request_headers)
    project_scope = extract_project_scope(request, request_headers)

    if cmd == "remember":
        if not arg:
            return MemoryCommandResult(
                command="remember",
                response_text=(
                    "Usage: `/remember [--global|--project] <fact, preference, or architectural decision>`"
                ),
                mutated=False,
            )
        kind, scope, category, content = _parse_remember_arguments(arg, project_scope)
        if not content:
            return MemoryCommandResult(
                command="remember",
                response_text="Please provide memory content to save after `/remember`.",
                mutated=False,
            )
        record = store.upsert_memory(
            content=content,
            kind=kind,
            project_scope=scope,
            category=category,
            source_session_id=session_id,
        )
        # Explicit /remember invalidates pinned session memory so the next turn sees it
        cache.invalidate(session_id)
        scope_label = f"{record.kind}" + (
            f" ({record.project_scope})" if record.project_scope else ""
        )
        return MemoryCommandResult(
            command="remember",
            response_text=(
                f"Saved to persistent memory (`{record.id}`, scope: `{scope_label}`):\n"
                f"> {record.content}"
            ),
            mutated=True,
        )

    if cmd == "forget":
        if not arg:
            return MemoryCommandResult(
                command="forget",
                response_text=(
                    "Usage: `/forget <memory_id | keyword | --all>`"
                ),
                mutated=False,
            )
        if arg.lower() in {"--all", "all"}:
            removed = store.clear_memories()
            cache.invalidate()
            return MemoryCommandResult(
                command="forget",
                response_text=f"Cleared {removed} memory entries from persistent storage.",
                mutated=removed > 0,
            )
        target_arg = arg
        target_kind: str | None = None
        target_scope: str | None = project_scope or None
        if target_arg.lower().startswith("--global"):
            target_kind = "global"
            target_scope = None
            target_arg = target_arg[len("--global") :].strip()
        elif target_arg.lower().startswith("--project"):
            target_kind = "project"
            target_arg = target_arg[len("--project") :].strip()
        if not target_arg:
            return MemoryCommandResult(
                command="forget",
                response_text=(
                    "Usage: `/forget [--global|--project] <memory_id | keyword | --all>`"
                ),
                mutated=False,
            )
        removed = store.delete_matching(
            target_arg,
            project_scope=target_scope,
            kind=target_kind,
        )
        if removed > 0:
            cache.invalidate(session_id)
            return MemoryCommandResult(
                command="forget",
                response_text=f"Removed {removed} matching memory entry(s) for `{target_arg}`.",
                mutated=True,
            )
        scope_hint = (
            f" in project `{project_scope}` (use `/forget --global {target_arg}` or exact memory ID to remove global entries)"
            if target_scope
            else ""
        )
        return MemoryCommandResult(
            command="forget",
            response_text=f"No matching memory found for `{target_arg}`{scope_hint}.",
            mutated=False,
        )

    if cmd == "memories":
        query_filter = arg if arg and arg.lower() not in {"all", "--all"} else None
        records = store.list_memories(
            query=query_filter,
            limit=50,
        )
        if not records:
            return MemoryCommandResult(
                command="memories",
                response_text="No persistent memories stored yet. Use `/remember <fact>` to add one.",
                mutated=False,
            )
        lines = [f"### Persistent Memories ({len(records)})"]
        for rec in records:
            scope_suffix = f" · `{rec.project_scope}`" if rec.project_scope else ""
            lines.append(
                f"- **`{rec.id}`** [{rec.kind}/{rec.category}{scope_suffix}]: {rec.content}"
            )
        return MemoryCommandResult(
            command="memories",
            response_text="\n".join(lines),
            mutated=False,
        )

    return None


async def stream_synthetic_memory_response(
    text: str,
    *,
    model: str,
    input_tokens: int = 1,
) -> AsyncIterator[StreamOutput]:
    """Emit a synthetic Anthropic Messages SSE stream for a local memory command."""
    message_id = f"msg_mem_{uuid.uuid4().hex[:16]}"
    output_tokens = max(1, len(text.split()))
    frames = (
        format_sse_event(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "content": [],
                    "model": model,
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": input_tokens,
                        "output_tokens": 0,
                    },
                },
            },
        ),
        format_sse_event(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        format_sse_event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": text},
            },
        ),
        format_sse_event(
            "content_block_stop",
            {"type": "content_block_stop", "index": 0},
        ),
        format_sse_event(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": output_tokens},
            },
        ),
        format_sse_event(
            "message_stop",
            {"type": "message_stop"},
        ),
    )
    yield StreamOutput(frames)

