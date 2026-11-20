"""Persistent Cross-Session Memory & Context Caching Layer for Free Claude Code."""

from .commands import (
    MemoryCommandResult,
    execute_memory_command,
    parse_memory_command,
    stream_synthetic_memory_response,
)
from .distiller import (
    DistillationCompleter,
    distill_turn_memories,
    extract_deterministic_facts,
    schedule_turn_memory_distillation,
)
from .injection import (
    SessionMemoryCache,
    extract_latest_user_text,
    extract_message_text,
    extract_project_scope,
    format_long_term_memory_block,
    get_default_session_memory_cache,
    inject_memory_into_native_body,
    inject_memory_into_request,
    inject_memory_into_system,
    resolve_session_memory_block,
)
from .models import VALID_MEMORY_KINDS, MemoryKind, MemoryRecord
from .store import (
    DuplicateMemoryError,
    MemoryStore,
    get_default_memory_store,
    normalize_project_scope,
)

__all__ = [
    "VALID_MEMORY_KINDS",
    "DistillationCompleter",
    "DuplicateMemoryError",
    "MemoryCommandResult",
    "MemoryKind",
    "MemoryRecord",
    "MemoryStore",
    "SessionMemoryCache",
    "distill_turn_memories",
    "execute_memory_command",
    "extract_deterministic_facts",
    "extract_latest_user_text",
    "extract_message_text",
    "extract_project_scope",
    "format_long_term_memory_block",
    "get_default_memory_store",
    "get_default_session_memory_cache",
    "inject_memory_into_native_body",
    "inject_memory_into_request",
    "inject_memory_into_system",
    "normalize_project_scope",
    "parse_memory_command",
    "resolve_session_memory_block",
    "schedule_turn_memory_distillation",
    "stream_synthetic_memory_response",
]

