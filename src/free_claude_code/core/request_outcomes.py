"""Request-scoped diagnostic fields shared by routing and HTTP delivery."""

from contextvars import ContextVar
from dataclasses import dataclass

from .failures import find_execution_failure


@dataclass
class RequestOutcome:
    """Mutable fields shared with the request's response and cleanup tasks."""

    provider_id: str | None = None
    model: str | None = None
    api_key_number: int = 1
    failure_reason: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    pruned_tokens: int = 0
    routed_tier: str = ""
    routing_reason: str = ""
    fallback_count: int = 0
    session_id: str = ""


current_request_outcome: ContextVar[RequestOutcome | None] = ContextVar(
    "request_outcome", default=None
)


def record_request_route(
    provider_id: str,
    model: str,
    *,
    api_key_number: int = 1,
    routed_tier: str | None = None,
    routing_reason: str | None = None,
) -> None:
    outcome = current_request_outcome.get()
    if outcome is not None:
        outcome.provider_id = provider_id
        outcome.model = model
        outcome.api_key_number = max(1, int(api_key_number))
        if routed_tier is not None:
            outcome.routed_tier = routed_tier
        if routing_reason is not None:
            outcome.routing_reason = routing_reason


def record_request_usage(
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> None:
    outcome = current_request_outcome.get()
    if outcome is None:
        return
    if input_tokens > 0:
        outcome.input_tokens = max(outcome.input_tokens, int(input_tokens))
    if output_tokens > 0:
        outcome.output_tokens = max(outcome.output_tokens, int(output_tokens))
    if cache_read_tokens > 0:
        outcome.cache_read_tokens = max(
            outcome.cache_read_tokens, int(cache_read_tokens)
        )
    if cache_creation_tokens > 0:
        outcome.cache_creation_tokens = max(
            outcome.cache_creation_tokens, int(cache_creation_tokens)
        )


def record_request_pruned_tokens(pruned_tokens: int) -> None:
    outcome = current_request_outcome.get()
    if outcome is not None and pruned_tokens > 0:
        outcome.pruned_tokens += int(pruned_tokens)


def record_request_fallback() -> None:
    outcome = current_request_outcome.get()
    if outcome is not None:
        outcome.fallback_count += 1


def record_request_failure(reason: str) -> None:
    outcome = current_request_outcome.get()
    if outcome is not None and outcome.failure_reason is None:
        outcome.failure_reason = reason


def record_request_exception(error: BaseException) -> None:
    failure = find_execution_failure(error)
    record_request_failure(failure.kind.value if failure else type(error).__name__)
