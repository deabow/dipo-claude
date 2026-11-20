"""LM Studio provider implementation (OpenAI-compatible chat completions).

Switched from LM Studio's native Anthropic Messages endpoint (2026-07-04):
the newer ``/v1/messages`` path renders Claude Code conversations through the
model's jinja chat template with strict role-alternation rules and a fragile
``[TOOL_CALLS]`` parser — observed leaking control tokens into tool names
(``[TOOL_CALLS]Read``) and dumping whole tool calls into text
(``Read[ARGS]{...}``), which ends agent runs silently. The OpenAI
``/v1/chat/completions`` path is LM Studio's mature parsing route, and fcc's
OpenAI provider layers its own native tool-call assembly and think-tag parsing on top.
"""

import asyncio
import time
from collections.abc import Mapping
from typing import Any

import httpx2
from loguru import logger
from openai import Omit

from free_claude_code.core.anthropic import ReasoningReplayMode
from free_claude_code.core.reasoning import ReasoningEffort
from free_claude_code.providers.admission import ProviderAdmissionController
from free_claude_code.providers.base import ProviderConfig
from free_claude_code.providers.canonical_failures import (
    context_window_exceeded_provider_failure,
)
from free_claude_code.providers.history_negotiation import HistoryModeCache
from free_claude_code.providers.openai_chat import (
    NamedEffortReasoning,
    OpenAIChatProfile,
    OpenAIChatProvider,
    OpenAIChatRequestPolicy,
)

from .tokens import estimate_prepared_input_tokens

_PROFILE = OpenAIChatProfile(
    OpenAIChatRequestPolicy(
        provider_name="LMSTUDIO",
        reasoning_replay=ReasoningReplayMode.REASONING_CONTENT,
        compact_tool_descriptions=True,
    ),
    NamedEffortReasoning(
        (
            (ReasoningEffort.MINIMAL, "low"),
            (ReasoningEffort.LOW, "low"),
            (ReasoningEffort.MEDIUM, "medium"),
            (ReasoningEffort.HIGH, "high"),
            (ReasoningEffort.XHIGH, "high"),
            (ReasoningEffort.MAX, "high"),
        ),
        disabled_value="none",
        enabled_value="high",
        budget_field="reasoning_tokens",
        use_extra_body=True,
    ),
)


class LMStudioProvider(OpenAIChatProvider):
    """LM Studio via its OpenAI-compatible chat completions endpoint."""

    # LM Studio truncates the stream silently (no terminal event) when the
    # prompt exceeds the loaded context. Refuse clearly over-budget prompts
    # up front as a context-window failure so protocol adapters can tell their
    # clients to compact/retry instead of letting the stream die silently.
    _CONTEXT_CACHE_TTL_S = 30.0

    def __init__(
        self,
        config: ProviderConfig,
        *,
        admission: ProviderAdmissionController,
        history_cache: HistoryModeCache | None = None,
    ):
        super().__init__(
            config,
            profile=_PROFILE,
            admission=admission,
            history_cache=history_cache,
            validate_prepared_body=self._validate_context_budget,
        )
        self._loaded_context_cache: tuple[float, dict[str, int]] | None = None
        self._loaded_context_lock = asyncio.Lock()

    async def _validate_context_budget(self, body: Mapping[str, Any]) -> None:
        raw_model = body.get("model")
        requested_model = raw_model.strip() if isinstance(raw_model, str) else None
        loaded_context = await self._loaded_context_length(requested_model)
        if loaded_context is None:
            return
        # The estimate is cl100k-based and undercounts local tokenizers
        # (observed ~8% low vs devstral); a request above 90% of the loaded
        # context is already past where client-side compaction should have
        # fired, and letting it through risks a silent LM Studio truncation.
        budget = int(loaded_context * 0.9)
        estimate = estimate_prepared_input_tokens(body, budget=budget)
        if estimate > budget:
            raise context_window_exceeded_provider_failure(
                f"Estimated provider input ({estimate} tokens) exceeds the safe "
                f"LM Studio context budget ({budget} tokens; 90% of loaded "
                f"context {loaded_context})."
            )

    @staticmethod
    def _select_loaded_context(
        loaded_by_id: Mapping[str, int],
        requested_model: str | None,
    ) -> int | None:
        if not loaded_by_id:
            return None
        if requested_model:
            exact = loaded_by_id.get(requested_model)
            if exact is not None:
                return exact
            lowered = requested_model.lower()
            for model_id, ctx in loaded_by_id.items():
                if model_id.lower() == lowered:
                    return ctx
            for model_id, ctx in loaded_by_id.items():
                if model_id.lower().endswith(f"/{lowered}") or lowered.endswith(
                    f"/{model_id.lower()}"
                ):
                    return ctx
        if len(loaded_by_id) == 1:
            return next(iter(loaded_by_id.values()))
        return None

    async def _loaded_context_length(
        self, requested_model: str | None = None
    ) -> int | None:
        """Best-effort loaded context length for the requested model, cached."""
        async with self._loaded_context_lock:
            if self._loaded_context_cache is not None:
                cached_at, cached_map = self._loaded_context_cache
                if time.monotonic() - cached_at < self._CONTEXT_CACHE_TTL_S:
                    return self._select_loaded_context(cached_map, requested_model)

            loaded_by_id: dict[str, int] = {}
            try:
                root = self._base_url
                root = root[: -len("/v1")] if root.endswith("/v1") else root
                response = await self._client.get(
                    f"{root}/api/v0/models",
                    cast_to=httpx2.Response,
                    options={
                        "timeout": 2.0,
                        "max_retries": 0,
                        "follow_redirects": False,
                        "headers": {
                            "Authorization": Omit(),
                            "OpenAI-Organization": Omit(),
                            "OpenAI-Project": Omit(),
                        },
                    },
                )
                for model in response.json().get("data", []):
                    if not isinstance(model, Mapping):
                        continue
                    if model.get("state") != "loaded":
                        continue
                    ctx = model.get("loaded_context_length")
                    model_id = model.get("id")
                    if (
                        isinstance(model_id, str)
                        and model_id
                        and isinstance(ctx, int)
                        and not isinstance(ctx, bool)
                        and ctx > 0
                    ):
                        loaded_by_id[model_id] = ctx
            except Exception as error:  # unavailable metadata permits generation
                logger.debug(
                    "LMSTUDIO context validation unavailable: {}", type(error).__name__
                )
            self._loaded_context_cache = (time.monotonic(), loaded_by_id)
            return self._select_loaded_context(loaded_by_id, requested_model)
