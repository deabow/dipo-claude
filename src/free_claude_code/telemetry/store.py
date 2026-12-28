"""Persistent SQLite WAL telemetry store, Budget Guard, and Live X-Ray Inspector buffer."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from free_claude_code.config.paths import config_dir_path

from .pricing import estimate_request_cost


def telemetry_database_path() -> Path:
    """Return the path to the persistent telemetry SQLite database."""
    return config_dir_path() / "telemetry.db"


@dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """One recorded inference request with token, cost, cache, and routing metrics."""

    request_id: str
    timestamp: str
    epoch_sec: float
    wire_api: str
    provider_id: str
    model: str
    api_key_number: int
    status_code: int
    outcome: str
    duration_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    pruned_tokens: int = 0
    estimated_cost_usd: float = 0.0
    cache_savings_usd: float = 0.0
    routed_tier: str = ""
    routing_reason: str = ""
    fallback_count: int = 0
    failure_reason: str = ""
    session_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LiveInspectorBuffer:
    """Thread-safe ring buffer holding the most recent inference traces for Live X-Ray."""

    def __init__(self, maxlen: int = 120) -> None:
        self._maxlen = max(10, maxlen)
        self._items: deque[dict[str, Any]] = deque(maxlen=self._maxlen)
        self._lock = threading.RLock()

    def push(self, event: TelemetryEvent) -> None:
        with self._lock:
            self._items.appendleft(event.to_dict())

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        clamped = max(1, min(int(limit), self._maxlen))
        with self._lock:
            return list(self._items)[:clamped]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class TelemetryStore:
    """Thread-safe SQLite WAL store for usage, cost, latency, and cache-savings analytics."""

    def __init__(
        self,
        db_path: Path | None = None,
        inspector: LiveInspectorBuffer | None = None,
    ) -> None:
        self._db_path = db_path
        self._inspector = inspector or LiveInspectorBuffer()
        self._lock = threading.RLock()
        self._initialized_paths: set[Path] = set()

    @property
    def db_path(self) -> Path:
        return self._db_path if self._db_path is not None else telemetry_database_path()

    @property
    def inspector(self) -> LiveInspectorBuffer:
        return self._inspector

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

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _init_schema(conn: sqlite3.Connection) -> None:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS telemetry_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    epoch_sec REAL NOT NULL,
                    wire_api TEXT NOT NULL DEFAULT '',
                    provider_id TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    api_key_number INTEGER NOT NULL DEFAULT 1,
                    status_code INTEGER NOT NULL DEFAULT 0,
                    outcome TEXT NOT NULL DEFAULT 'success',
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
                    pruned_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                    cache_savings_usd REAL NOT NULL DEFAULT 0.0,
                    routed_tier TEXT NOT NULL DEFAULT '',
                    routing_reason TEXT NOT NULL DEFAULT '',
                    fallback_count INTEGER NOT NULL DEFAULT 0,
                    failure_reason TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_epoch
                    ON telemetry_requests(epoch_sec DESC);
                CREATE INDEX IF NOT EXISTS idx_telemetry_provider_model
                    ON telemetry_requests(provider_id, model, epoch_sec DESC);
                """
            )

    def record(
        self,
        *,
        request_id: str,
        wire_api: str,
        provider_id: str | None,
        model: str | None,
        api_key_number: int = 1,
        status_code: int | None = 200,
        outcome: str = "success",
        duration_ms: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_creation_tokens: int = 0,
        pruned_tokens: int = 0,
        routed_tier: str = "",
        routing_reason: str = "",
        fallback_count: int = 0,
        failure_reason: str | None = None,
        session_id: str | None = None,
    ) -> TelemetryEvent:
        """Persist one telemetry event and push it into the Live X-Ray Inspector."""
        now_dt = datetime.now(UTC)
        now_epoch = time.time()
        cost_usd, saved_usd = estimate_request_cost(
            provider_id=provider_id,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_creation_tokens=cache_creation_tokens,
        )
        event = TelemetryEvent(
            request_id=request_id or "",
            timestamp=now_dt.isoformat(),
            epoch_sec=now_epoch,
            wire_api=wire_api or "",
            provider_id=provider_id or "unknown",
            model=model or "unknown",
            api_key_number=max(1, int(api_key_number or 1)),
            status_code=int(status_code or 0),
            outcome=outcome or "success",
            duration_ms=round(max(0.0, float(duration_ms)), 2),
            input_tokens=max(0, int(input_tokens)),
            output_tokens=max(0, int(output_tokens)),
            cache_read_tokens=max(0, int(cache_read_tokens)),
            cache_creation_tokens=max(0, int(cache_creation_tokens)),
            pruned_tokens=max(0, int(pruned_tokens)),
            estimated_cost_usd=cost_usd,
            cache_savings_usd=saved_usd,
            routed_tier=routed_tier or "",
            routing_reason=routing_reason or "",
            fallback_count=max(0, int(fallback_count)),
            failure_reason=failure_reason or "",
            session_id=session_id or "",
        )
        self._inspector.push(event)
        with self._lock, self._connection() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_requests (
                    request_id, timestamp, epoch_sec, wire_api, provider_id, model,
                    api_key_number, status_code, outcome, duration_ms,
                    input_tokens, output_tokens, cache_read_tokens,
                    cache_creation_tokens, pruned_tokens,
                    estimated_cost_usd, cache_savings_usd,
                    routed_tier, routing_reason, fallback_count,
                    failure_reason, session_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.request_id,
                    event.timestamp,
                    event.epoch_sec,
                    event.wire_api,
                    event.provider_id,
                    event.model,
                    event.api_key_number,
                    event.status_code,
                    event.outcome,
                    event.duration_ms,
                    event.input_tokens,
                    event.output_tokens,
                    event.cache_read_tokens,
                    event.cache_creation_tokens,
                    event.pruned_tokens,
                    event.estimated_cost_usd,
                    event.cache_savings_usd,
                    event.routed_tier,
                    event.routing_reason,
                    event.fallback_count,
                    event.failure_reason,
                    event.session_id,
                ),
            )
        return event

    def summary(self, *, hours: int = 24) -> dict[str, Any]:
        """Return aggregate KPIs over the requested lookback window."""
        cutoff = time.time() - max(1, int(hours)) * 3600
        with self._lock, self._connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_requests,
                    SUM(CASE WHEN outcome = 'success' THEN 1 ELSE 0 END) AS success_requests,
                    SUM(CASE WHEN outcome = 'failure' THEN 1 ELSE 0 END) AS failed_requests,
                    SUM(CASE WHEN outcome = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_requests,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens,
                    COALESCE(SUM(pruned_tokens), 0) AS pruned_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd,
                    COALESCE(SUM(cache_savings_usd), 0.0) AS cache_savings_usd,
                    COALESCE(SUM(fallback_count), 0) AS total_fallbacks,
                    COALESCE(AVG(duration_ms), 0.0) AS avg_duration_ms
                FROM telemetry_requests
                WHERE epoch_sec >= ?
                """,
                (cutoff,),
            ).fetchone()
            latencies = [
                float(r["duration_ms"])
                for r in conn.execute(
                    "SELECT duration_ms FROM telemetry_requests WHERE epoch_sec >= ? ORDER BY duration_ms ASC",
                    (cutoff,),
                ).fetchall()
            ]
        total = int(row["total_requests"] or 0)
        success = int(row["success_requests"] or 0)
        in_tok = int(row["input_tokens"] or 0)
        cache_read = int(row["cache_read_tokens"] or 0)
        total_prompt = in_tok + cache_read
        cache_hit_pct = (
            round((cache_read / total_prompt) * 100.0, 2) if total_prompt > 0 else 0.0
        )
        p95_ms = (
            round(latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))], 2)
            if latencies
            else 0.0
        )
        return {
            "window_hours": hours,
            "total_requests": total,
            "success_requests": success,
            "failed_requests": int(row["failed_requests"] or 0),
            "cancelled_requests": int(row["cancelled_requests"] or 0),
            "success_rate_pct": round((success / total) * 100.0, 2) if total else 100.0,
            "input_tokens": in_tok,
            "output_tokens": int(row["output_tokens"] or 0),
            "cache_read_tokens": cache_read,
            "cache_creation_tokens": int(row["cache_creation_tokens"] or 0),
            "pruned_tokens": int(row["pruned_tokens"] or 0),
            "cache_hit_pct": cache_hit_pct,
            "estimated_cost_usd": round(float(row["estimated_cost_usd"] or 0.0), 6),
            "cache_savings_usd": round(float(row["cache_savings_usd"] or 0.0), 6),
            "total_fallbacks": int(row["total_fallbacks"] or 0),
            "avg_duration_ms": round(float(row["avg_duration_ms"] or 0.0), 2),
            "p95_duration_ms": p95_ms,
        }

    def provider_breakdown(self, *, hours: int = 24) -> list[dict[str, Any]]:
        """Return per-provider & per-model usage, latency, error rate, and cost."""
        cutoff = time.time() - max(1, int(hours)) * 3600
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    provider_id,
                    model,
                    COUNT(*) AS requests,
                    SUM(CASE WHEN outcome = 'success' THEN 1 ELSE 0 END) AS successes,
                    SUM(CASE WHEN outcome = 'failure' THEN 1 ELSE 0 END) AS failures,
                    COALESCE(AVG(duration_ms), 0.0) AS avg_duration_ms,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(pruned_tokens), 0) AS pruned_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS cost_usd,
                    COALESCE(SUM(cache_savings_usd), 0.0) AS savings_usd
                FROM telemetry_requests
                WHERE epoch_sec >= ?
                GROUP BY provider_id, model
                ORDER BY requests DESC, cost_usd DESC
                LIMIT 50
                """,
                (cutoff,),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            reqs = int(r["requests"] or 0)
            in_tok = int(r["input_tokens"] or 0)
            cache_r = int(r["cache_read_tokens"] or 0)
            prompt_tot = in_tok + cache_r
            result.append(
                {
                    "provider_id": str(r["provider_id"]),
                    "model": str(r["model"]),
                    "requests": reqs,
                    "successes": int(r["successes"] or 0),
                    "failures": int(r["failures"] or 0),
                    "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 2),
                    "input_tokens": in_tok,
                    "output_tokens": int(r["output_tokens"] or 0),
                    "cache_read_tokens": cache_r,
                    "cache_hit_pct": round((cache_r / prompt_tot) * 100.0, 2)
                    if prompt_tot
                    else 0.0,
                    "pruned_tokens": int(r["pruned_tokens"] or 0),
                    "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                    "savings_usd": round(float(r["savings_usd"] or 0.0), 6),
                }
            )
        return result

    def recent_events(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return recent events from the Live X-Ray buffer, falling back to SQLite."""
        buffered = self._inspector.recent(limit=limit)
        if buffered:
            return buffered
        clamped = max(1, min(int(limit), 200))
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM telemetry_requests
                ORDER BY epoch_sec DESC
                LIMIT ?
                """,
                (clamped,),
            ).fetchall()
        return [dict(r) for r in rows]

    def current_spend_usd(self) -> dict[str, float]:
        """Return today's (UTC) and last-30-days spend in USD for Budget Guard."""
        now = datetime.now(UTC)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        month_start = (now - timedelta(days=30)).timestamp()
        with self._lock, self._connection() as conn:
            daily = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM telemetry_requests WHERE epoch_sec >= ?",
                (day_start,),
            ).fetchone()[0]
            monthly = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM telemetry_requests WHERE epoch_sec >= ?",
                (month_start,),
            ).fetchone()[0]
        return {
            "daily_usd": round(float(daily or 0.0), 6),
            "monthly_usd": round(float(monthly or 0.0), 6),
        }

    def check_budget(
        self,
        *,
        daily_budget_usd: float | None,
        monthly_budget_usd: float | None,
    ) -> dict[str, Any]:
        """Evaluate whether daily or monthly spend exceeds configured budget caps."""
        spend = self.current_spend_usd()
        daily_exceeded = (
            daily_budget_usd is not None
            and daily_budget_usd > 0
            and spend["daily_usd"] >= daily_budget_usd
        )
        monthly_exceeded = (
            monthly_budget_usd is not None
            and monthly_budget_usd > 0
            and spend["monthly_usd"] >= monthly_budget_usd
        )
        return {
            "daily_usd": spend["daily_usd"],
            "monthly_usd": spend["monthly_usd"],
            "daily_budget_usd": daily_budget_usd,
            "monthly_budget_usd": monthly_budget_usd,
            "daily_exceeded": daily_exceeded,
            "monthly_exceeded": monthly_exceeded,
            "exceeded": daily_exceeded or monthly_exceeded,
        }

    def clear(self) -> int:
        """Delete all stored telemetry rows and clear the live inspector buffer."""
        self._inspector.clear()
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM telemetry_requests")
            return int(cur.rowcount or 0)


_DEFAULT_STORE: TelemetryStore | None = None
_DEFAULT_LOCK = threading.Lock()


def get_default_telemetry_store() -> TelemetryStore:
    """Return the process-wide default TelemetryStore singleton."""
    global _DEFAULT_STORE
    with _DEFAULT_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = TelemetryStore()
        return _DEFAULT_STORE
