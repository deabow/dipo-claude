"""Zero-latency asynchronous memory distillation from user turns and session compactions."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping

from loguru import logger

from free_claude_code.core.anthropic.models import MessagesRequest
from free_claude_code.core.cache_affinity import extract_cache_affinity_key

from .injection import extract_latest_user_text, extract_project_scope
from .models import MemoryKind, MemoryRecord
from .store import MemoryStore

_PREFERENCE_PATTERNS: tuple[tuple[re.Pattern[str], MemoryKind, str], ...] = (
    (
        re.compile(
            r"\b(?:always|never)\s+(?:use|prefer|write|format|run)\s+([^\r\n.!?]{4,180})",
            re.IGNORECASE,
        ),
        "global",
        "preference",
    ),
    (
        re.compile(
            r"\b(?:i\s+prefer|my\s+preferred\s+(?:stack|language|style|framework)\s+is)\s+([^\r\n.!?]{4,180})",
            re.IGNORECASE,
        ),
        "global",
        "preference",
    ),
    (
        re.compile(
            r"\b(?:remember\s+that|note\s+that|keep\s+in\s+mind\s+that)\s+([^\r\n.!?]{6,200})",
            re.IGNORECASE,
        ),
        "project",
        "decision",
    ),
    (
        re.compile(
            r"\b(?:architectural\s+decision|we\s+decided\s+to|our\s+architecture\s+uses)\s*:?\s*([^\r\n.!?]{6,200})",
            re.IGNORECASE,
        ),
        "project",
        "architecture",
    ),
)

_COMPACT_TRIGGER_RE = re.compile(
    r"(?:/compact\b|summarize\s+the\s+conversation\s+so\s+far|<compact_summary>)",
    re.IGNORECASE,
)

DistillationCompleter = Callable[[str], Awaitable[str | None]]

_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def extract_deterministic_facts(
    user_text: str,
    *,
    project_scope: str = "",
) -> list[tuple[MemoryKind, str, str, str]]:
    """Extract explicit durable facts/preferences/decisions from a user turn without blocking."""
    results: list[tuple[MemoryKind, str, str, str]] = []
    if not user_text or user_text.lstrip().startswith("/"):
        return results

    for pattern, default_kind, category in _PREFERENCE_PATTERNS:
        for match in pattern.finditer(user_text):
            full_sentence = match.group(0).strip().rstrip(".,;:")
            if len(full_sentence) < 10:
                continue
            kind: MemoryKind = (
                default_kind
                if default_kind == "global" or project_scope
                else "global"
            )
            scope = project_scope if kind == "project" else ""
            results.append((kind, scope, category, full_sentence))

    if _COMPACT_TRIGGER_RE.search(user_text) and len(user_text) > 24:
        summary_snippet = " ".join(user_text.strip().split())[:240]
        results.append(
            (
                "session",
                project_scope,
                "session_summary",
                f"Compacted session context: {summary_snippet}",
            )
        )

    return results


async def distill_turn_memories(
    request: MessagesRequest,
    *,
    store: MemoryStore,
    request_headers: Mapping[str, str] | None = None,
    llm_completer: DistillationCompleter | None = None,
) -> list[MemoryRecord]:
    """Extract and upsert durable facts from a user turn or session compaction asynchronously."""
    user_text = extract_latest_user_text(request)
    if not user_text or user_text.lstrip().startswith("/"):
        return []

    project_scope = extract_project_scope(request, request_headers)
    session_id = extract_cache_affinity_key(request_headers)
    extracted = extract_deterministic_facts(user_text, project_scope=project_scope)

    saved: list[MemoryRecord] = []
    for kind, scope, category, content in extracted:
        try:
            record = store.upsert_memory(
                content=content,
                kind=kind,
                project_scope=scope,
                category=category,
                source_session_id=session_id,
            )
            saved.append(record)
        except Exception as exc:
            logger.debug("Memory distillation upsert skipped: {}", exc)

    if llm_completer is not None and not saved and len(user_text) >= 40:
        try:
            llm_summary = await llm_completer(user_text)
            if llm_summary and llm_summary.strip() and llm_summary.strip().upper() != "NONE":
                kind_to_use: MemoryKind = "project" if project_scope else "global"
                record = store.upsert_memory(
                    content=llm_summary.strip(),
                    kind=kind_to_use,
                    project_scope=project_scope if kind_to_use == "project" else "",
                    category="distilled",
                    source_session_id=session_id,
                )
                saved.append(record)
        except Exception as exc:
            logger.debug("Async LLM memory distillation skipped: {}", exc)

    return saved


def schedule_turn_memory_distillation(
    request: MessagesRequest,
    *,
    store: MemoryStore,
    request_headers: Mapping[str, str] | None = None,
    llm_completer: DistillationCompleter | None = None,
) -> asyncio.Task[None] | None:
    """Schedule background zero-latency memory distillation on the running event loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    async def _job() -> None:
        try:
            await distill_turn_memories(
                request,
                store=store,
                request_headers=request_headers,
                llm_completer=llm_completer,
            )
        except Exception as exc:
            logger.debug("Background memory distillation error: {}", exc)

    task = loop.create_task(_job(), name="fcc-memory-distillation")
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task

