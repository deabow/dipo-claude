"""Cross-request provider/model candidate cooldown and health circuit breaker."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from free_claude_code.core.failures import ExecutionFailure, FailureKind

from ..routing import ProviderModelCandidate, ProviderModelTarget

CandidateKey = tuple[str, str, int]

DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 30.0
DEFAULT_FAILURE_COOLDOWN_SECONDS = 25.0
MAX_COOLDOWN_SECONDS = 300.0
DEFAULT_FAILURE_THRESHOLD = 2


@dataclass(slots=True)
class CandidateHealthState:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_reason: str = ""


class CandidateHealthRegistry:
    """Thread-safe cross-request cooldown tracker for provider/model/key candidates."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        rate_limit_cooldown: float = DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS,
        failure_cooldown: float = DEFAULT_FAILURE_COOLDOWN_SECONDS,
    ) -> None:
        self._clock = clock
        self._failure_threshold = max(1, failure_threshold)
        self._rate_limit_cooldown = rate_limit_cooldown
        self._failure_cooldown = failure_cooldown
        self._lock = threading.RLock()
        self._states: dict[CandidateKey, CandidateHealthState] = {}

    @staticmethod
    def _key(target: ProviderModelTarget) -> CandidateKey:
        return (target.provider_id, target.provider_model, target.api_key_number)

    def record_success(self, target: ProviderModelTarget) -> None:
        with self._lock:
            self._states.pop(self._key(target), None)

    def record_rate_limit(
        self,
        target: ProviderModelTarget,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        now = self._clock()
        delay = (
            retry_after_seconds
            if retry_after_seconds is not None and retry_after_seconds > 0
            else self._rate_limit_cooldown
        )
        clamped = min(float(delay), MAX_COOLDOWN_SECONDS)
        with self._lock:
            state = self._states.setdefault(self._key(target), CandidateHealthState())
            state.consecutive_failures += 1
            state.cooldown_until = max(state.cooldown_until, now + clamped)
            state.last_reason = "rate_limit"

    def record_failure(
        self,
        target: ProviderModelTarget,
        *,
        failure: ExecutionFailure | None = None,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        code = (
            status_code
            if status_code is not None
            else (failure.status_code if failure is not None else None)
        )
        kind = failure.kind if failure is not None else None

        if code == 429 or kind is FailureKind.RATE_LIMIT:
            self.record_rate_limit(target, retry_after_seconds=retry_after_seconds)
            return

        is_transient_health_error = (
            (code is not None and code >= 500)
            or kind
            in {
                FailureKind.TIMEOUT,
                FailureKind.OVERLOADED,
                FailureKind.UPSTREAM,
                FailureKind.UNAVAILABLE,
            }
        )
        if not is_transient_health_error:
            return

        now = self._clock()
        with self._lock:
            state = self._states.setdefault(self._key(target), CandidateHealthState())
            state.consecutive_failures += 1
            state.last_reason = kind.value if kind is not None else f"http_{code}"
            if state.consecutive_failures >= self._failure_threshold:
                exponent = min(state.consecutive_failures - self._failure_threshold, 3)
                cooldown = min(
                    self._failure_cooldown * (2**exponent),
                    MAX_COOLDOWN_SECONDS,
                )
                state.cooldown_until = max(state.cooldown_until, now + cooldown)

    def cooldown_remaining(self, target: ProviderModelTarget) -> float:
        now = self._clock()
        with self._lock:
            state = self._states.get(self._key(target))
            if state is None or state.cooldown_until <= now:
                return 0.0
            return state.cooldown_until - now

    def is_cooling_down(self, target: ProviderModelTarget) -> bool:
        return self.cooldown_remaining(target) > 0.0

    def order_candidates(
        self,
        candidates: tuple[ProviderModelCandidate, ...],
    ) -> tuple[ProviderModelCandidate, ...]:
        """Put healthy candidates ahead of cooling-down ones; preserve order within each group."""
        if len(candidates) <= 1:
            return candidates
        now = self._clock()
        healthy: list[ProviderModelCandidate] = []
        cooling: list[tuple[float, int, ProviderModelCandidate]] = []
        with self._lock:
            for idx, candidate in enumerate(candidates):
                state = self._states.get(self._key(candidate.target))
                if state is not None and state.cooldown_until > now:
                    cooling.append((state.cooldown_until, idx, candidate))
                else:
                    healthy.append(candidate)
        if not cooling:
            return candidates
        if not healthy:
            # All candidates are cooling down: try the ones expiring soonest first.
            cooling.sort(key=lambda item: (item[0], item[1]))
            return tuple(item[2] for item in cooling)
        cooling.sort(key=lambda item: (item[0], item[1]))
        return tuple([*healthy, *(item[2] for item in cooling)])

    def reset(self) -> None:
        with self._lock:
            self._states.clear()


_DEFAULT_HEALTH_REGISTRY = CandidateHealthRegistry()


def get_default_candidate_health_registry() -> CandidateHealthRegistry:
    """Return the process-wide candidate cooldown & health registry."""
    return _DEFAULT_HEALTH_REGISTRY
