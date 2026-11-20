"""Local LLM behaviors for Ollama (/api/show, num_ctx, keep_alive) and llama.cpp (/props, cache_prompt, id_slot)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx2
from loguru import logger
from openai import AsyncOpenAI, Omit

from free_claude_code.core.cache_affinity import extract_cache_affinity_key

from .behavior import OpenAIChatBehavior
from .profiles import OpenAIChatProfile

DEFAULT_OLLAMA_NUM_CTX = 32768
DEFAULT_OLLAMA_KEEP_ALIVE = "30m"
_LOCAL_META_CACHE_TTL_S = 60.0
_NUM_CTX_PARAM_RE = re.compile(r"(?m)^\s*num_ctx\s+(\d+)\b")


def _strip_v1_root(base_url: object) -> str:
    root = str(base_url).rstrip("/")
    return root[: -len("/v1")] if root.endswith("/v1") else root


def _resolve_ollama_num_ctx_override(explicit: int | None) -> int | None:
    if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit >= 1024:
        return explicit
    raw_env = os.environ.get("OLLAMA_NUM_CTX", "").strip()
    if raw_env:
        try:
            parsed = int(raw_env)
            if parsed >= 1024:
                return parsed
        except ValueError:
            pass
    return None


def _resolve_ollama_keep_alive(explicit: str | None) -> str:
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    raw_env = os.environ.get("OLLAMA_KEEP_ALIVE", "").strip()
    return raw_env or DEFAULT_OLLAMA_KEEP_ALIVE


def _extract_ollama_show_context(payload: object) -> tuple[int | None, int | None]:
    """Return ``(model_max_ctx, modelfile_num_ctx)`` from an Ollama ``/api/show`` JSON payload."""
    if not isinstance(payload, Mapping):
        return None, None

    model_max: int | None = None
    model_info = payload.get("model_info")
    if isinstance(model_info, Mapping):
        for key, value in model_info.items():
            if (
                isinstance(key, str)
                and key.endswith(".context_length")
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value > 0
            ):
                model_max = value if model_max is None else max(model_max, value)

    detected_param: int | None = None
    parameters = payload.get("parameters")
    if isinstance(parameters, str) and parameters:
        match = _NUM_CTX_PARAM_RE.search(parameters)
        if match:
            val = int(match.group(1))
            if val > 0:
                detected_param = val

    return model_max, detected_param


class OllamaChatBehavior(OpenAIChatBehavior):
    """Query Ollama ``/api/show`` once per model and inject safe ``options.num_ctx`` + ``keep_alive``."""

    def __init__(
        self,
        profile: OpenAIChatProfile,
        *,
        num_ctx: int | None = None,
        keep_alive: str | None = None,
    ) -> None:
        super().__init__(profile)
        self._num_ctx_override = num_ctx
        self._keep_alive = keep_alive
        self._show_cache: dict[str, tuple[float, int | None, int | None]] = {}
        self._show_lock = asyncio.Lock()

    async def _fetch_show_context(
        self, client: AsyncOpenAI, model: str
    ) -> tuple[int | None, int | None]:
        cached = self._show_cache.get(model)
        if cached is not None:
            cached_at, cached_max, cached_param = cached
            if time.monotonic() - cached_at < _LOCAL_META_CACHE_TTL_S:
                return cached_max, cached_param

        async with self._show_lock:
            cached = self._show_cache.get(model)
            if cached is not None:
                cached_at, cached_max, cached_param = cached
                if time.monotonic() - cached_at < _LOCAL_META_CACHE_TTL_S:
                    return cached_max, cached_param

            model_max: int | None = None
            detected_param: int | None = None
            try:
                root = _strip_v1_root(client.base_url)
                response = await client.post(
                    f"{root}/api/show",
                    cast_to=httpx2.Response,
                    body={"model": model},
                    options={
                        "timeout": 1.5,
                        "max_retries": 0,
                        "follow_redirects": False,
                        "headers": {
                            "Authorization": Omit(),
                            "OpenAI-Organization": Omit(),
                            "OpenAI-Project": Omit(),
                        },
                    },
                )
                if response.is_success:
                    model_max, detected_param = _extract_ollama_show_context(
                        response.json()
                    )
            except Exception as error:
                logger.debug(
                    "OLLAMA /api/show unavailable for model {}: {}",
                    model,
                    type(error).__name__,
                )
            self._show_cache[model] = (time.monotonic(), model_max, detected_param)
            return model_max, detected_param

    async def prepare_create_body_async(
        self,
        body: dict[str, Any],
        *,
        client: AsyncOpenAI | None = None,
        request_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        del request_headers
        result = self.prepare_create_body(body)
        model = result.get("model")
        model_max: int | None = None
        detected_param: int | None = None
        if client is not None and isinstance(model, str) and model.strip():
            model_max, detected_param = await self._fetch_show_context(
                client, model.strip()
            )

        override = _resolve_ollama_num_ctx_override(self._num_ctx_override)
        if override is not None:
            target_ctx = min(override, model_max) if model_max else override
        else:
            baseline = max(detected_param or 0, DEFAULT_OLLAMA_NUM_CTX)
            target_ctx = min(baseline, model_max) if model_max else baseline

        updated = dict(result)
        existing_options = updated.get("options")
        options = dict(existing_options) if isinstance(existing_options, Mapping) else {}
        if "num_ctx" not in options:
            options["num_ctx"] = target_ctx
        updated["options"] = options
        updated.setdefault("keep_alive", _resolve_ollama_keep_alive(self._keep_alive))
        return updated


class LlamaCppChatBehavior(OpenAIChatBehavior):
    """Query llama.cpp ``/props`` once and inject ``cache_prompt`` + session-affinity ``id_slot``."""

    def __init__(self, profile: OpenAIChatProfile) -> None:
        super().__init__(profile)
        self._props_cache: tuple[float, int | None, int | None] | None = None
        self._props_lock = asyncio.Lock()

    async def _fetch_props(self, client: AsyncOpenAI) -> tuple[int | None, int | None]:
        if self._props_cache is not None:
            cached_at, total_slots, n_ctx = self._props_cache
            if time.monotonic() - cached_at < _LOCAL_META_CACHE_TTL_S:
                return total_slots, n_ctx

        async with self._props_lock:
            if self._props_cache is not None:
                cached_at, total_slots, n_ctx = self._props_cache
                if time.monotonic() - cached_at < _LOCAL_META_CACHE_TTL_S:
                    return total_slots, n_ctx

            total_slots = None
            n_ctx = None
            try:
                root = _strip_v1_root(client.base_url)
                response = await client.get(
                    f"{root}/props",
                    cast_to=httpx2.Response,
                    options={
                        "timeout": 1.5,
                        "max_retries": 0,
                        "follow_redirects": False,
                        "headers": {
                            "Authorization": Omit(),
                            "OpenAI-Organization": Omit(),
                            "OpenAI-Project": Omit(),
                        },
                    },
                )
                if response.is_success:
                    payload = response.json()
                    if isinstance(payload, Mapping):
                        raw_slots = payload.get("total_slots")
                        if (
                            isinstance(raw_slots, int)
                            and not isinstance(raw_slots, bool)
                            and raw_slots > 0
                        ):
                            total_slots = raw_slots
                        gen_settings = payload.get("default_generation_settings")
                        if isinstance(gen_settings, Mapping):
                            raw_ctx = gen_settings.get("n_ctx")
                            if (
                                isinstance(raw_ctx, int)
                                and not isinstance(raw_ctx, bool)
                                and raw_ctx > 0
                            ):
                                n_ctx = raw_ctx
            except Exception as error:
                logger.debug(
                    "LLAMACPP /props unavailable: {}", type(error).__name__
                )
            self._props_cache = (time.monotonic(), total_slots, n_ctx)
            return total_slots, n_ctx

    @staticmethod
    def _derive_slot_seed(
        body: Mapping[str, Any],
        request_headers: Mapping[str, str] | None,
    ) -> str:
        affinity = extract_cache_affinity_key(request_headers)
        if affinity:
            return affinity
        messages = body.get("messages")
        system_msg = None
        first_user = None
        if isinstance(messages, list):
            for msg in messages:
                if not isinstance(msg, Mapping):
                    continue
                role = msg.get("role")
                if role == "system" and system_msg is None:
                    system_msg = msg.get("content")
                elif role == "user" and first_user is None:
                    first_user = msg.get("content")
                    if system_msg is not None:
                        break
        return json.dumps(
            {"system": system_msg, "first_user": first_user},
            sort_keys=True,
            ensure_ascii=False,
        )

    async def prepare_create_body_async(
        self,
        body: dict[str, Any],
        *,
        client: AsyncOpenAI | None = None,
        request_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        result = self.prepare_create_body(body)
        total_slots: int | None = None
        if client is not None:
            total_slots, _n_ctx = await self._fetch_props(client)

        updated = dict(result)
        updated.setdefault("cache_prompt", True)
        if "id_slot" not in updated and total_slots is not None and total_slots > 0:
            seed = self._derive_slot_seed(updated, request_headers)
            slot_hash = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16)
            updated["id_slot"] = slot_hash % total_slots
        return updated
