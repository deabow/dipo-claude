"""Log one final inference outcome after HTTP delivery and owned cleanup."""

import asyncio
import codecs
import json
from time import monotonic

from loguru import logger
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from free_claude_code.core.anthropic.stream_contracts import SSEEvent
from free_claude_code.core.anthropic.streaming.decoder import AnthropicSSEDecoder
from free_claude_code.core.request_outcomes import (
    RequestOutcome,
    current_request_outcome,
    record_request_exception,
    record_request_failure,
    record_request_usage,
)
from free_claude_code.core.trace import extract_claude_session_id_from_headers
from free_claude_code.telemetry import get_default_telemetry_store

from .generation_paths import generation_api
from .request_ids import get_request_id

_FAILURE_EVENTS = frozenset({"error", "response.error", "response.failed"})
_OBSERVED_EVENTS = frozenset(
    {
        "error",
        "response.error",
        "response.failed",
        "message_start",
        "message_delta",
        "response.completed",
    }
)


def _extract_usage_from_dict(data: dict) -> None:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        message = data.get("message")
        if isinstance(message, dict) and isinstance(message.get("usage"), dict):
            usage = message["usage"]
        else:
            response = data.get("response")
            if isinstance(response, dict) and isinstance(response.get("usage"), dict):
                usage = response["usage"]
            else:
                usage = data.get("usageMetadata")
    if not isinstance(usage, dict):
        return
    in_tok = int(
        usage.get("input_tokens")
        or usage.get("prompt_tokens")
        or usage.get("promptTokenCount")
        or 0
    )
    out_tok = int(
        usage.get("output_tokens")
        or usage.get("completion_tokens")
        or usage.get("candidatesTokenCount")
        or 0
    )
    cache_read = int(
        usage.get("cache_read_input_tokens")
        or usage.get("cachedContentTokenCount")
        or (
            (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            if isinstance(usage.get("prompt_tokens_details"), dict)
            else 0
        )
        or (
            (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
            if isinstance(usage.get("input_tokens_details"), dict)
            else 0
        )
        or 0
    )
    cache_create = int(usage.get("cache_creation_input_tokens") or 0)
    if in_tok or out_tok or cache_read or cache_create:
        record_request_usage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_create,
        )


def _observe_event(event: SSEEvent) -> None:
    if isinstance(event.data, dict):
        _extract_usage_from_dict(event.data)
    kind = (
        event.event
        or event.data.get("type")
        or ("error" if "error" in event.data else None)
    )
    if not isinstance(kind, str) or kind not in _FAILURE_EVENTS:
        return
    response = event.data.get("response")
    payload = response if isinstance(response, dict) else event.data
    error = payload.get("error")
    error = error if isinstance(error, dict) else payload
    reason = error.get("code") or error.get("type")
    record_request_failure(reason if isinstance(reason, str) else str(kind))


class RequestOutcomeMiddleware:
    """Observe inference delivery without changing its body or control flow."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or generation_api(scope.get("path", "")) is None
        ):
            await self._app(scope, receive, send)
            return

        started = monotonic()
        outcome = RequestOutcome()
        req_headers = Headers(raw=scope.get("headers", []))
        outcome.session_id = (
            extract_claude_session_id_from_headers(req_headers) or ""
        )
        status_code: int | None = None
        completed = disconnected = cancelled = False
        decoder: AnthropicSSEDecoder | None = None
        is_json_response = False
        json_chunks: list[bytes] = []
        json_bytes_seen = 0
        text_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        wire_api_name = generation_api(scope["path"]) or ""

        async def receive_observed() -> Message:
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def send_observed(message: Message) -> None:
            nonlocal status_code, completed, decoder, disconnected
            nonlocal is_json_response, json_bytes_seen
            try:
                await send(message)
            except OSError:
                disconnected = True
                raise
            if message["type"] == "http.response.start":
                status_code = message["status"]
                content_type = Headers(raw=message.get("headers", [])).get(
                    "content-type", ""
                )
                if content_type.startswith("text/event-stream"):
                    decoder = AnthropicSSEDecoder(
                        event_names=None
                        if wire_api_name in {"gemini", "chat"}
                        else _OBSERVED_EVENTS
                    )
                elif "application/json" in content_type:
                    is_json_response = True
            elif message["type"] == "http.response.body":
                completed = not message.get("more_body", False)
                body_chunk = message.get("body", b"")
                if decoder is not None:
                    text = text_decoder.decode(body_chunk, final=completed)
                    for event in decoder.feed(text):
                        _observe_event(event)
                    if completed:
                        for event in decoder.finish():
                            _observe_event(event)
                elif is_json_response and body_chunk and json_bytes_seen < 524_288:
                    json_chunks.append(body_chunk)
                    json_bytes_seen += len(body_chunk)
                if is_json_response and completed and json_chunks:
                    try:
                        parsed = json.loads(b"".join(json_chunks))
                        if isinstance(parsed, dict):
                            _extract_usage_from_dict(parsed)
                    except (ValueError, TypeError):
                        pass

        token = current_request_outcome.set(outcome)
        try:
            await self._app(scope, receive_observed, send_observed)
        except asyncio.CancelledError:
            cancelled = True
            raise
        except BaseException as error:
            if not disconnected:
                record_request_exception(error)
                if status_code is None:
                    status_code = 500
            raise
        finally:
            current_request_outcome.reset(token)
            duration_ms = round((monotonic() - started) * 1000, 2)
            reason = outcome.failure_reason
            if reason is not None or (status_code is not None and status_code >= 400):
                result = "failure"
                reason = reason or f"http_{status_code}"
            elif (cancelled or disconnected) and not completed:
                result = "cancelled"
            elif not completed:
                result, reason = "failure", "incomplete_response"
            else:
                result = "success"
            logger.bind(
                event="request.completed",
                wire_api=wire_api_name,
                provider_id=outcome.provider_id,
                model=outcome.model,
                status_code=status_code,
                outcome=result,
                duration_ms=duration_ms,
                failure_reason=reason,
            ).info("Inference request {}", result)
            try:
                get_default_telemetry_store().record(
                    request_id=get_request_id() or "",
                    wire_api=wire_api_name,
                    provider_id=outcome.provider_id,
                    model=outcome.model,
                    api_key_number=outcome.api_key_number,
                    status_code=status_code,
                    outcome=result,
                    duration_ms=duration_ms,
                    input_tokens=outcome.input_tokens,
                    output_tokens=outcome.output_tokens,
                    cache_read_tokens=outcome.cache_read_tokens,
                    cache_creation_tokens=outcome.cache_creation_tokens,
                    pruned_tokens=outcome.pruned_tokens,
                    routed_tier=outcome.routed_tier,
                    routing_reason=outcome.routing_reason,
                    fallback_count=outcome.fallback_count,
                    failure_reason=reason,
                    session_id=outcome.session_id,
                )
            except Exception as exc:
                logger.debug("Telemetry recording skipped: {}", exc)
