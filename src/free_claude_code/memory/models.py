"""Data models for persistent cross-session memories."""

from dataclasses import dataclass
from typing import Literal

from free_claude_code.core.json_types import JsonObject

MemoryKind = Literal["global", "project", "session"]

VALID_MEMORY_KINDS: frozenset[str] = frozenset({"global", "project", "session"})


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """One durable memory entry stored in ~/.fcc/memory.db."""

    id: str
    kind: MemoryKind
    project_scope: str
    category: str
    content: str
    tags: str
    source_session_id: str | None
    created_at: str
    updated_at: str

    def as_dict(self) -> JsonObject:
        return {
            "id": self.id,
            "kind": self.kind,
            "project_scope": self.project_scope,
            "category": self.category,
            "content": self.content,
            "tags": self.tags,
            "source_session_id": self.source_session_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

