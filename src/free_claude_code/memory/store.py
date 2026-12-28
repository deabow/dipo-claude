"""Lightweight local SQLite + FTS5 persistent cross-session memory store."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from free_claude_code.config.paths import memory_database_path
from free_claude_code.core.json_types import JsonObject

from .models import VALID_MEMORY_KINDS, MemoryKind, MemoryRecord

_FTS_TOKEN_RE = re.compile(r"[\w]{2,}", re.UNICODE)
_WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):(/|$)")


class DuplicateMemoryError(ValueError):
    """Raised when updating a memory collides with another memory's fingerprint."""
_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "have",
        "what",
        "when",
        "where",
        "which",
        "into",
        "about",
        "please",
        "can",
        "you",
        "how",
        "does",
        "are",
        "was",
        "were",
        "will",
        "would",
        "could",
        "should",
        "not",
        "use",
        "using",
    }
)


def _detect_git_root(path_text: str) -> str | None:
    """Walk up from an existing local directory to find the enclosing Git repository root."""
    try:
        candidate = Path(path_text)
        if not candidate.exists():
            return None
        current = candidate if candidate.is_dir() else candidate.parent
        current = current.resolve()
        for parent in (current, *current.parents):
            if (parent / ".git").exists():
                return str(parent)
    except OSError:
        return None
    return None


def normalize_project_scope(scope: str | None) -> str:
    """Normalize a working directory or project path for consistent cross-platform lookup."""
    if not scope or not scope.strip():
        return ""
    raw = scope.strip()
    git_root = _detect_git_root(raw)
    cleaned = (git_root if git_root is not None else raw).replace("\\", "/")
    cleaned = _WINDOWS_DRIVE_RE.sub(
        lambda m: f"{m.group(1).lower()}:{m.group(2)}",
        cleaned,
    )
    if len(cleaned) > 1 and not (len(cleaned) == 3 and cleaned[1:] == ":/"):
        cleaned = cleaned.rstrip("/")
    return cleaned


def _escape_like(value: str) -> str:
    """Escape SQLite LIKE wildcard characters (\\, %, _)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _content_fingerprint(kind: str, project_scope: str, content: str) -> str:
    normalized = " ".join(content.strip().lower().split())
    payload = f"{kind}:{project_scope.lower()}:{normalized}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _build_fts_match_query(query: str) -> str:
    """Convert an arbitrary natural-language query into a safe FTS5 OR expression."""
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _FTS_TOKEN_RE.finditer(query):
        token = match.group(0).lower()
        if token in _STOP_WORDS or token in seen:
            continue
        seen.add(token)
        tokens.append(f'"{token}"*')
        if len(tokens) >= 16:
            break
    return " OR ".join(tokens)


class MemoryStore:
    """Thread-safe SQLite + FTS5 persistent memory repository."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        self._initialized_paths: set[Path] = set()

    @property
    def db_path(self) -> Path:
        return self._db_path if self._db_path is not None else memory_database_path()

    def _connect(self) -> sqlite3.Connection:
        path = self.db_path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            try:
                os.chmod(path.parent, 0o700)
            except OSError:
                pass
        conn = sqlite3.connect(str(path), timeout=10.0)
        if os.name != "nt":
            for db_file in (
                path,
                path.with_name(f"{path.name}-wal"),
                path.with_name(f"{path.name}-shm"),
            ):
                if db_file.exists():
                    try:
                        os.chmod(db_file, 0o600)
                    except OSError:
                        pass
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        if path not in self._initialized_paths:
            self._init_schema(conn)
            self._initialized_paths.add(path)
        return conn

    @staticmethod
    def _init_schema(conn: sqlite3.Connection) -> None:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL CHECK(kind IN ('global', 'project', 'session')),
                    project_scope TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    source_session_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_kind_scope
                    ON memories(kind, project_scope, updated_at DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    id UNINDEXED,
                    content,
                    category,
                    tags,
                    project_scope
                );
                """
            )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        raw_kind = str(row["kind"])
        kind: MemoryKind = (
            cast(MemoryKind, raw_kind)
            if raw_kind in VALID_MEMORY_KINDS
            else "global"
        )
        return MemoryRecord(
            id=str(row["id"]),
            kind=kind,
            project_scope=str(row["project_scope"] or ""),
            category=str(row["category"] or "general"),
            content=str(row["content"]),
            tags=str(row["tags"] or ""),
            source_session_id=(
                str(row["source_session_id"])
                if row["source_session_id"] is not None
                else None
            ),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_memory(
        self,
        *,
        content: str,
        kind: MemoryKind = "global",
        project_scope: str | None = None,
        category: str = "general",
        tags: str = "",
        source_session_id: str | None = None,
        memory_id: str | None = None,
    ) -> MemoryRecord:
        """Insert or update a memory entry and synchronize the FTS5 index."""
        cleaned_content = content.strip()
        if not cleaned_content:
            raise ValueError("Memory content must not be empty.")
        if kind not in VALID_MEMORY_KINDS:
            raise ValueError(f"Unsupported memory kind: {kind!r}")

        norm_scope = (
            ""
            if kind == "global"
            else normalize_project_scope(project_scope)
        )
        cleaned_category = category.strip() or "general"
        cleaned_tags = tags.strip()
        now = _utc_now_iso()
        fingerprint = _content_fingerprint(kind, norm_scope, cleaned_content)

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    existing = None
                    if memory_id:
                        existing = conn.execute(
                            "SELECT * FROM memories WHERE id = ?",
                            (memory_id,),
                        ).fetchone()
                    if existing is None:
                        existing = conn.execute(
                            "SELECT * FROM memories WHERE fingerprint = ?",
                            (fingerprint,),
                        ).fetchone()

                    if existing is not None:
                        record_id = str(existing["id"])
                        created_at = str(existing["created_at"])
                        conflict = conn.execute(
                            "SELECT id FROM memories WHERE fingerprint = ? AND id != ?",
                            (fingerprint, record_id),
                        ).fetchone()
                        if conflict is not None:
                            raise DuplicateMemoryError(
                                "A memory with identical content and scope already exists."
                            )
                        try:
                            conn.execute(
                                """
                                UPDATE memories
                                SET fingerprint = ?,
                                    kind = ?,
                                    project_scope = ?,
                                    category = ?,
                                    content = ?,
                                    tags = ?,
                                    source_session_id = COALESCE(?, source_session_id),
                                    updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    fingerprint,
                                    kind,
                                    norm_scope,
                                    cleaned_category,
                                    cleaned_content,
                                    cleaned_tags,
                                    source_session_id,
                                    now,
                                    record_id,
                                ),
                            )
                        except sqlite3.IntegrityError as exc:
                            raise DuplicateMemoryError(
                                "A memory with identical content and scope already exists."
                            ) from exc
                        conn.execute(
                            "DELETE FROM memories_fts WHERE id = ?",
                            (record_id,),
                        )
                    else:
                        record_id = memory_id or f"mem_{uuid.uuid4().hex[:12]}"
                        created_at = now
                        try:
                            conn.execute(
                                """
                                INSERT INTO memories (
                                    id, fingerprint, kind, project_scope, category,
                                    content, tags, source_session_id, created_at, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    record_id,
                                    fingerprint,
                                    kind,
                                    norm_scope,
                                    cleaned_category,
                                    cleaned_content,
                                    cleaned_tags,
                                    source_session_id,
                                    created_at,
                                    now,
                                ),
                            )
                        except sqlite3.IntegrityError as exc:
                            raise DuplicateMemoryError(
                                "A memory with identical content and scope already exists."
                            ) from exc

                    conn.execute(
                        """
                        INSERT INTO memories_fts (id, content, category, tags, project_scope)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            record_id,
                            cleaned_content,
                            cleaned_category,
                            cleaned_tags,
                            norm_scope,
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM memories WHERE id = ?",
                        (record_id,),
                    ).fetchone()
                    assert row is not None
                    return self._row_to_record(row)
            finally:
                conn.close()

    def update_memory(
        self,
        memory_id: str,
        *,
        content: str,
        kind: MemoryKind = "global",
        project_scope: str | None = None,
        category: str = "general",
        tags: str = "",
        source_session_id: str | None = None,
    ) -> MemoryRecord | None:
        """Update an existing memory entry by ID, raising DuplicateMemoryError on fingerprint collision."""
        if self.get_memory(memory_id) is None:
            return None
        return self.upsert_memory(
            memory_id=memory_id,
            content=content,
            kind=kind,
            project_scope=project_scope,
            category=category,
            tags=tags,
            source_session_id=source_session_id,
        )

    def get_memory(self, memory_id: str) -> MemoryRecord | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM memories WHERE id = ?",
                    (memory_id,),
                ).fetchone()
                return self._row_to_record(row) if row is not None else None
            finally:
                conn.close()

    def list_memories(
        self,
        *,
        kind: str | None = None,
        project_scope: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[MemoryRecord]:
        """List memories with optional kind, project_scope, and FTS query filter."""
        with self._lock:
            conn = self._connect()
            try:
                if query and query.strip():
                    fts_query = _build_fts_match_query(query)
                    if fts_query:
                        sql = """
                            SELECT m.*
                            FROM memories_fts f
                            JOIN memories m ON m.id = f.id
                            WHERE memories_fts MATCH ?
                        """
                        params: list[object] = [fts_query]
                        if kind and kind in VALID_MEMORY_KINDS:
                            sql += " AND m.kind = ?"
                            params.append(kind)
                        if project_scope is not None and project_scope.strip():
                            norm = normalize_project_scope(project_scope)
                            sql += " AND (m.project_scope = ? OR m.kind = 'global')"
                            params.append(norm)
                        sql += " ORDER BY bm25(memories_fts), m.updated_at DESC LIMIT ?"
                        params.append(max(1, limit))
                        rows = conn.execute(sql, params).fetchall()
                        return [self._row_to_record(r) for r in rows]

                sql = "SELECT * FROM memories WHERE 1=1"
                params = []
                if kind and kind in VALID_MEMORY_KINDS:
                    sql += " AND kind = ?"
                    params.append(kind)
                if project_scope is not None and project_scope.strip():
                    norm = normalize_project_scope(project_scope)
                    sql += " AND project_scope = ?"
                    params.append(norm)
                sql += " ORDER BY updated_at DESC LIMIT ?"
                params.append(max(1, limit))
                rows = conn.execute(sql, params).fetchall()
                return [self._row_to_record(r) for r in rows]
            finally:
                conn.close()

    def search_relevant_memories(
        self,
        *,
        project_scope: str | None = None,
        query: str | None = None,
        max_global: int = 8,
        max_project: int = 8,
        max_session: int = 4,
    ) -> list[MemoryRecord]:
        """Retrieve relevant global, project-scoped, and session summary memories."""
        norm_scope = normalize_project_scope(project_scope)
        results: list[MemoryRecord] = []
        seen_ids: set[str] = set()

        def _add(records: list[MemoryRecord], cap: int) -> None:
            count = 0
            for rec in records:
                if rec.id in seen_ids:
                    continue
                seen_ids.add(rec.id)
                results.append(rec)
                count += 1
                if count >= cap:
                    break

        with self._lock:
            conn = self._connect()
            try:
                fts_query = _build_fts_match_query(query) if query else ""

                # 1. Global memories (FTS ranked first if query matches, then recent)
                global_records: list[MemoryRecord] = []
                if fts_query:
                    rows = conn.execute(
                        """
                        SELECT m.*
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.id
                        WHERE memories_fts MATCH ? AND m.kind = 'global'
                        ORDER BY bm25(memories_fts), m.updated_at DESC
                        LIMIT ?
                        """,
                        (fts_query, max_global),
                    ).fetchall()
                    global_records.extend(self._row_to_record(r) for r in rows)

                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE kind = 'global'
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (max_global,),
                ).fetchall()
                global_records.extend(self._row_to_record(r) for r in rows)
                _add(global_records, max_global)

                # 2. Project-scoped memories (matching current project or FTS query)
                project_records: list[MemoryRecord] = []
                if norm_scope:
                    if fts_query:
                        rows = conn.execute(
                            """
                            SELECT m.*
                            FROM memories_fts f
                            JOIN memories m ON m.id = f.id
                            WHERE memories_fts MATCH ?
                              AND m.kind = 'project'
                              AND (m.project_scope = ? OR m.project_scope = '')
                            ORDER BY bm25(memories_fts), m.updated_at DESC
                            LIMIT ?
                            """,
                            (fts_query, norm_scope, max_project),
                        ).fetchall()
                        project_records.extend(self._row_to_record(r) for r in rows)

                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE kind = 'project' AND (project_scope = ? OR project_scope = '')
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (norm_scope, max_project),
                    ).fetchall()
                    project_records.extend(self._row_to_record(r) for r in rows)
                elif fts_query:
                    rows = conn.execute(
                        """
                        SELECT m.*
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.id
                        WHERE memories_fts MATCH ? AND m.kind = 'project'
                        ORDER BY bm25(memories_fts), m.updated_at DESC
                        LIMIT ?
                        """,
                        (fts_query, max_project),
                    ).fetchall()
                    project_records.extend(self._row_to_record(r) for r in rows)
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE kind = 'project'
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (max_project,),
                    ).fetchall()
                    project_records.extend(self._row_to_record(r) for r in rows)
                _add(project_records, max_project)

                # 3. Session summaries
                session_records: list[MemoryRecord] = []
                if norm_scope:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE kind = 'session' AND (project_scope = ? OR project_scope = '')
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (norm_scope, max_session),
                    ).fetchall()
                    session_records.extend(self._row_to_record(r) for r in rows)
                elif fts_query:
                    rows = conn.execute(
                        """
                        SELECT m.*
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.id
                        WHERE memories_fts MATCH ? AND m.kind = 'session'
                        ORDER BY bm25(memories_fts), m.updated_at DESC
                        LIMIT ?
                        """,
                        (fts_query, max_session),
                    ).fetchall()
                    session_records.extend(self._row_to_record(r) for r in rows)
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE kind = 'session'
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (max_session,),
                    ).fetchall()
                    session_records.extend(self._row_to_record(r) for r in rows)
                _add(session_records, max_session)

                return results
            finally:
                conn.close()

    def delete_memory(self, memory_id: str) -> bool:
        """Delete a single memory by ID."""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "DELETE FROM memories WHERE id = ?",
                        (memory_id,),
                    )
                    conn.execute(
                        "DELETE FROM memories_fts WHERE id = ?",
                        (memory_id,),
                    )
                    return cur.rowcount > 0
            finally:
                conn.close()

    def delete_matching(
        self,
        query: str,
        *,
        project_scope: str | None = None,
        kind: str | None = None,
    ) -> int:
        """Delete memories by exact ID, escaped ID prefix, or escaped substring match."""
        target = query.strip()
        if not target:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    exact = conn.execute(
                        "SELECT id FROM memories WHERE id = ?",
                        (target,),
                    ).fetchone()
                    if exact is not None:
                        mem_id = str(exact["id"])
                        conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
                        conn.execute("DELETE FROM memories_fts WHERE id = ?", (mem_id,))
                        return 1

                    escaped = _escape_like(target)
                    like_pattern = f"%{escaped}%"
                    prefix_pattern = f"{escaped}%"
                    sql = (
                        "SELECT id FROM memories "
                        "WHERE (content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' OR id LIKE ? ESCAPE '\\')"
                    )
                    params: list[object] = [like_pattern, like_pattern, prefix_pattern]
                    if kind and kind in VALID_MEMORY_KINDS:
                        sql += " AND kind = ?"
                        params.append(kind)
                    if project_scope is not None and project_scope.strip():
                        norm = normalize_project_scope(project_scope)
                        sql += " AND project_scope = ?"
                        params.append(norm)
                    rows = conn.execute(sql, params).fetchall()
                    ids = [str(r["id"]) for r in rows]
                    for mem_id in ids:
                        conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
                        conn.execute("DELETE FROM memories_fts WHERE id = ?", (mem_id,))
                    return len(ids)
            finally:
                conn.close()

    def clear_memories(
        self,
        *,
        kind: str | None = None,
        project_scope: str | None = None,
    ) -> int:
        """Clear all memories or those matching kind / project_scope."""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    sql = "SELECT id FROM memories WHERE 1=1"
                    params: list[object] = []
                    if kind and kind in VALID_MEMORY_KINDS:
                        sql += " AND kind = ?"
                        params.append(kind)
                    if project_scope is not None and project_scope.strip():
                        sql += " AND project_scope = ?"
                        params.append(normalize_project_scope(project_scope))
                    rows = conn.execute(sql, params).fetchall()
                    ids = [str(r["id"]) for r in rows]
                    for mem_id in ids:
                        conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
                        conn.execute("DELETE FROM memories_fts WHERE id = ?", (mem_id,))
                    return len(ids)
            finally:
                conn.close()

    def stats(self) -> JsonObject:
        """Return counts by memory kind."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT kind, COUNT(*) AS cnt FROM memories GROUP BY kind"
                ).fetchall()
                counts: dict[str, int] = {"global": 0, "project": 0, "session": 0}
                for row in rows:
                    k = str(row["kind"])
                    if k in counts:
                        counts[k] = int(row["cnt"])
                return {
                    "total": sum(counts.values()),
                    "global": counts["global"],
                    "project": counts["project"],
                    "session": counts["session"],
                    "db_path": str(self.db_path),
                }
            finally:
                conn.close()

    @staticmethod
    def _normalize_semantic_text(text: str) -> str:
        """Normalize Arabic & English text for character-ngram semantic similarity."""
        lowered = text.lower().strip()
        # Normalize common Arabic orthographic variants so fuzzy recall works cleanly.
        table = str.maketrans(
            {
                "أ": "ا",
                "إ": "ا",
                "آ": "ا",
                "ة": "ه",
                "ى": "ي",
                "ؤ": "و",
                "ئ": "ي",
            }
        )
        return re.sub(r"\s+", " ", lowered.translate(table))

    @classmethod
    def _trigram_counts(cls, text: str) -> dict[str, int]:
        norm = cls._normalize_semantic_text(text)
        if not norm:
            return {}
        padded = f" {norm} "
        counts: dict[str, int] = {}
        for i in range(max(0, len(padded) - 2)):
            tri = padded[i : i + 3]
            counts[tri] = counts.get(tri, 0) + 1
        return counts

    @classmethod
    def _cosine_similarity(cls, a: dict[str, int], b: dict[str, int]) -> float:
        if not a or not b:
            return 0.0
        dot = sum(val * b.get(key, 0) for key, val in a.items())
        if dot <= 0:
            return 0.0
        norm_a = sum(v * v for v in a.values()) ** 0.5
        norm_b = sum(v * v for v in b.values()) ** 0.5
        if norm_a <= 0 or norm_b <= 0:
            return 0.0
        return dot / (norm_a * norm_b)

    def hybrid_search_memories(
        self,
        *,
        query: str,
        kind: str | None = None,
        project_scope: str | None = None,
        limit: int = 20,
        min_similarity: float = 0.14,
    ) -> list[MemoryRecord]:
        """Hybrid search combining SQLite FTS5 BM25 with Unicode trigram cosine similarity.

        Finds conceptual/morphological Arabic & English matches even when exact FTS5
        keywords differ (e.g. Arabic variants or typos).
        """
        fts_hits = self.list_memories(
            kind=kind,
            project_scope=project_scope,
            query=query,
            limit=limit,
        )
        if len(fts_hits) >= limit:
            return fts_hits[:limit]

        q_vec = self._trigram_counts(query)
        if not q_vec:
            return fts_hits

        candidates = self.list_memories(
            kind=kind,
            project_scope=project_scope,
            query=None,
            limit=400,
        )
        seen_ids = {rec.id for rec in fts_hits}
        scored: list[tuple[float, MemoryRecord]] = []
        for rec in candidates:
            if rec.id in seen_ids:
                continue
            haystack = f"{rec.content} {rec.category} {rec.tags}"
            sim = self._cosine_similarity(q_vec, self._trigram_counts(haystack))
            if sim >= min_similarity:
                scored.append((sim, rec))
        scored.sort(key=lambda item: item[0], reverse=True)
        merged = list(fts_hits)
        for _, rec in scored:
            merged.append(rec)
            if len(merged) >= limit:
                break
        return merged

    def export_memories(
        self,
        *,
        kind: str | None = None,
        project_scope: str | None = None,
    ) -> list[JsonObject]:
        """Export stored memories as a portable list of dicts."""
        records = self.list_memories(
            kind=kind,
            project_scope=project_scope,
            query=None,
            limit=5000,
        )
        return [rec.as_dict() for rec in records]

    def import_memories(self, items: list[dict[str, object]]) -> dict[str, int]:
        """Import memories from an exported JSON list, deduplicating safely."""
        imported = 0
        skipped = 0
        for item in items:
            if not isinstance(item, dict):
                skipped += 1
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                skipped += 1
                continue
            raw_kind = str(item.get("kind") or "project").strip().lower()
            kind: MemoryKind = (
                cast(MemoryKind, raw_kind)
                if raw_kind in VALID_MEMORY_KINDS
                else "project"
            )
            project_scope = str(item.get("project_scope") or "").strip() or None
            category = str(item.get("category") or "general").strip() or "general"
            tags = str(item.get("tags") or "").strip()
            try:
                self.upsert_memory(
                    content=content,
                    kind=kind,
                    project_scope=project_scope,
                    category=category,
                    tags=tags,
                )
                imported += 1
            except ValueError:
                skipped += 1
        return {"imported": imported, "skipped": skipped}


_DEFAULT_STORE: MemoryStore | None = None
_DEFAULT_STORE_LOCK = threading.Lock()


def get_default_memory_store() -> MemoryStore:
    """Return the shared default MemoryStore pointing at ~/.fcc/memory.db."""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = MemoryStore()
        return _DEFAULT_STORE

