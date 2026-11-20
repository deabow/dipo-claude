"""Sprint 1 comprehensive tests: CI/packaging, reliability, cache preservation, local LLMs, tool repair, and hardening."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from free_claude_code.api.admin_routes import _check_local_provider
from free_claude_code.api.app import create_app
from free_claude_code.api.ports import ApiServices
from free_claude_code.application.model_metadata import ProviderModelInfo
from free_claude_code.application.routing import ModelRouter, supports_native_messages
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic import (
    ContentType,
    MessagesRequest,
    ThinkTagParser,
    compact_tool_description,
)
from free_claude_code.core.anthropic.passthrough import NativeMessagesRequest
from free_claude_code.core.anthropic.tool_calls import MessagesToolCallBuffer
from free_claude_code.core.chat_completions.tool_calls import (
    TextToolCallExtractor,
    extract_text_channel_tool_calls,
    repair_tool_arguments,
)
from free_claude_code.core.gemini.response import function_arguments as gemini_function_arguments
from free_claude_code.core.openai_responses.messages_request import _arguments as responses_parse_arguments
from free_claude_code.core.openai_responses.tool_calls import ResponsesToolCallBuffer
from free_claude_code.core.reasoning import ReasoningCapability, ReasoningPolicy
from free_claude_code.memory import MemoryStore
from free_claude_code.messaging.platforms.voice_flow import MAX_AUDIO_SIZE_BYTES, VoiceNoteFlow, VoiceNoteRequest
from free_claude_code.messaging.transcription import TranscriptionService
from free_claude_code.providers.admission import ProviderAdmissionController, ProviderOperationKind
from free_claude_code.providers.base import ProviderConfig
from free_claude_code.providers.groq.client import GroqProvider
from free_claude_code.providers.lmstudio.client import LMStudioProvider
from free_claude_code.providers.openai_chat import OPENAI_CHAT_PROFILES, OpenAIChatProvider
from free_claude_code.providers.openai_chat.local_behaviors import (
    LlamaCppChatBehavior,
    OllamaChatBehavior,
)
from free_claude_code.providers.openai_chat.transport import _should_extract_think_tags
from free_claude_code.providers.openai_codex.provider import _resolve_codex_session_id
from free_claude_code.runtime.provider_manager import ProviderRuntimeManager
from scripts import check_version_policy, publish_release, validate_release


# ---------------------------------------------------------------------------
# 1. CI, Packaging Policy & Release Scripts Alignment
# ---------------------------------------------------------------------------


def test_ci_packaging_and_release_scripts_aligned_with_dipo_claude_code() -> None:
    pyproject_text = Path("pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "dipo-claude-code"' in pyproject_text
    assert 'requires-python = ">=3.12"' in pyproject_text
    assert publish_release.distribution_names("2.5.0") == (
        "dipo_claude_code-2.5.0-py3-none-any.whl",
        "dipo_claude_code-2.5.0.tar.gz",
    )
    readme = Path("README.md").read_text(encoding="utf-8")
    assert "--noconftest" not in readme
    assert "dipo-claude-code" in check_version_policy.check_packaging.__code__.co_consts
    assert "dipo-claude-code" in validate_release.validate.__code__.co_consts


# ---------------------------------------------------------------------------
# 2. Admission Capacity, Probe Thundering Herd & Auth Quarantine
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rate_window_widening_below_capacity_does_not_stall(monkeypatch) -> None:
    from free_claude_code.providers import admission_capacity as capacity_module
    from free_claude_code.providers.admission_policy import ProviderAdmissionLimits

    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(capacity_module, "time", SimpleNamespace(monotonic=lambda: clock.now))

    limiter = capacity_module.ProviderCapacityLimiter(
        ProviderAdmissionLimits(rate_limit=5, rate_window=10.0, max_concurrency=5, max_attempts=3)
    )
    # Record 1 admission and set _last_discarded_at as if window tightened earlier while < capacity
    assert await limiter.acquire(lambda: True)
    limiter.release()
    limiter._last_discarded_at = 95.0

    # Widening rate_window from 10s -> 60s when len(_admission_times)=1 < rate_limit=5 must NOT stall
    limiter.reconfigure(
        ProviderAdmissionLimits(rate_limit=5, rate_window=60.0, max_concurrency=5, max_attempts=3)
    )
    acquired = await asyncio.wait_for(limiter.acquire(lambda: True), timeout=0.2)
    assert acquired is True
    limiter.release()


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://api.example.com/v1/messages")
    resp = httpx.Response(status, request=req)
    return httpx.HTTPStatusError(f"HTTP {status}", request=req, response=resp)


@pytest.mark.asyncio
async def test_probe_400_does_not_cause_thundering_herd_and_reelects_single_probe() -> None:
    controller = ProviderAdmissionController(
        provider_name="TEST", base_delay=0.0, max_delay=0.0, jitter=0.0
    )
    leader_exec = controller.start_execution(model="m1")
    follower1_exec = controller.start_execution(model="m1")
    follower2_exec = controller.start_execution(model="m1")

    leader = await leader_exec.open_attempt(ProviderOperationKind.GENERATION)
    assert (await leader.fail(_http_status_error(503))).retry_allowed
    await leader.aclose()

    probe1 = await leader_exec.open_attempt(ProviderOperationKind.GENERATION)
    f1_task = asyncio.create_task(follower1_exec.open_attempt(ProviderOperationKind.GENERATION))
    f2_task = asyncio.create_task(follower2_exec.open_attempt(ProviderOperationKind.GENERATION))
    await asyncio.sleep(0)
    assert not f1_task.done() and not f2_task.done()

    # Probe fails with user-specific 400 -> must NOT wake BOTH followers at once!
    decision = await probe1.fail(_http_status_error(400))
    assert not decision.retryable
    await probe1.aclose()

    done, pending = await asyncio.wait({f1_task, f2_task}, timeout=0.2, return_when=asyncio.FIRST_COMPLETED)
    assert len(done) == 1
    assert len(pending) == 1  # Second waiter stayed gated while elected single probe tests upstream!

    next_probe = done.pop().result()
    await next_probe.accept()
    await next_probe.aclose()

    remaining_task = pending.pop()
    resumed = await asyncio.wait_for(remaining_task, timeout=0.5)
    await resumed.accept()
    await resumed.aclose()


@pytest.mark.asyncio
async def test_auth_401_403_quarantines_credential_and_fails_waiters() -> None:
    controller = ProviderAdmissionController(
        provider_name="TEST", base_delay=0.0, max_delay=0.0, jitter=0.0, auth_quarantine_seconds=30.0
    )
    leader_exec = controller.start_execution(model="m1")
    follower_exec = controller.start_execution(model="m1")

    attempt1 = await leader_exec.open_attempt(ProviderOperationKind.GENERATION)
    assert (await attempt1.fail(_http_status_error(503))).retry_allowed
    await attempt1.aclose()

    probe = await leader_exec.open_attempt(ProviderOperationKind.GENERATION)
    follower_task = asyncio.create_task(follower_exec.open_attempt(ProviderOperationKind.GENERATION))
    await asyncio.sleep(0)

    await probe.fail(_http_status_error(401))
    await probe.aclose()

    assert controller.is_quarantined is True
    with pytest.raises(Exception):
        await asyncio.wait_for(follower_task, timeout=0.5)

    # New request during quarantine fails immediately without upstream attempt
    new_exec = controller.start_execution(model="m1")
    with pytest.raises(httpx.HTTPStatusError):
        await new_exec.open_attempt(ProviderOperationKind.GENERATION)
    controller.clear_quarantine()
    assert controller.is_quarantined is False


# ---------------------------------------------------------------------------
# 3. Native Anthropic Fallback & Persistent Memory Injection + Header Forwarding
# ---------------------------------------------------------------------------


def test_route_native_messages_preserves_translated_fallbacks_and_injects_memory(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    store.upsert_memory(
        content="Always run ruff check before committing.",
        kind="project",
        project_scope="/repo/app",
    )
    settings = Settings(
        anthropic_api_keys="sk-ant-test",
        open_router_api_keys="sk-or-test",
        model="anthropic/claude-sonnet-4-6",
        model_fallbacks=("open_router/anthropic/claude-sonnet-4",),
    )
    router = ModelRouter(settings)
    resolved = router.resolve("claude-sonnet-4-6")
    assert supports_native_messages(resolved.primary.provider_id)
    assert not supports_native_messages(resolved.fallbacks[0].target.provider_id)

    native_req = NativeMessagesRequest(
        {
            "model": "claude-sonnet-4-6",
            "max_tokens": 100,
            "system": [
                {
                    "type": "text",
                    "text": "Working directory: /repo/app\nBase system.",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": "Help me commit changes."}],
        }
    )
    routed = router.route_native_messages(native_req, resolved, memory_store=store)
    assert len(routed.resolved.fallbacks) == 1
    assert routed.resolved.fallbacks[0].target.provider_id == "open_router"
    sys_blocks = routed.request.body["system"]
    assert isinstance(sys_blocks, list)
    assert "<long_term_memory>" in sys_blocks[0]["text"]
    assert "Always run ruff check before committing." in sys_blocks[0]["text"]
    assert sys_blocks[0]["cache_control"] == {"type": "ephemeral"}


# ---------------------------------------------------------------------------
# 4. Codex Deterministic Session ID & Adaptation Cache Reload Survival
# ---------------------------------------------------------------------------


def test_codex_session_id_is_deterministic_across_turns() -> None:
    req_turn1 = MessagesRequest.model_validate(
        {
            "model": "gpt-5",
            "max_tokens": 50,
            "system": "System instructions",
            "tools": [{"name": "Read", "input_schema": {"type": "object"}}],
            "messages": [{"role": "user", "content": "Open app.py"}],
        }
    )
    req_turn2 = MessagesRequest.model_validate(
        {
            "model": "gpt-5",
            "max_tokens": 50,
            "system": "System instructions",
            "tools": [{"name": "Read", "input_schema": {"type": "object"}}],
            "messages": [
                {"role": "user", "content": "Open app.py"},
                {"role": "assistant", "content": "Reading..."},
                {"role": "user", "content": "Now edit line 4"},
            ],
        }
    )
    sid1 = _resolve_codex_session_id(None, request=req_turn1)
    sid2 = _resolve_codex_session_id(None, request=req_turn2)
    assert sid1.startswith("codex-") and sid1 == sid2

    # Header overrides fallback deterministically
    assert _resolve_codex_session_id({"x-claude-code-session-id": "sess-xyz"}, request=req_turn1) == "sess-xyz"


@pytest.mark.asyncio
async def test_adaptation_cache_persists_across_runtime_manager_replace() -> None:
    s1 = Settings(groq_api_keys="gsk-test-1", together_api_keys="tog-test-1", model="groq/qwen/qwen3-32b")
    manager = ProviderRuntimeManager(s1)
    try:
        lease1 = await manager.acquire()
        try:
            groq1 = await lease1.resolve_provider("groq")
            tog1 = await lease1.resolve_provider("together")
        finally:
            await lease1.release()

        assert isinstance(groq1, GroqProvider)
        assert isinstance(tog1, OpenAIChatProvider)
        groq1._behavior.learn_reasoning_vocabulary("qwen/qwen3-32b", frozenset({"none", "default"}))
        tog1._chat._output_caps.learn("meta-llama/Llama-3.3-70B", 4096)
        tog1._chat._text_only.learn("legacy-text-only")

        s2 = Settings(groq_api_keys="gsk-test-2", together_api_keys="tog-test-2", model="groq/qwen/qwen3-32b")

        async def noop_commit() -> None:
            return None

        await manager.replace(s2, commit=noop_commit)
        lease2 = await manager.acquire()
        try:
            groq2 = await lease2.resolve_provider("groq")
            tog2 = await lease2.resolve_provider("together")
        finally:
            await lease2.release()

        assert isinstance(groq2, GroqProvider)
        assert isinstance(tog2, OpenAIChatProvider)
        assert groq2._behavior._model_reasoning_vocabularies["qwen/qwen3-32b"] == frozenset({"none", "default"})
        assert tog2._chat._output_caps._caps["meta-llama/Llama-3.3-70B"] == 4096
        assert "legacy-text-only" in tog2._chat._text_only._models
    finally:
        await manager.close()


# ---------------------------------------------------------------------------
# 5. Ollama, llama.cpp & LM Studio Exact Context Matching
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ollama_behavior_queries_api_show_once_and_injects_num_ctx_keep_alive(monkeypatch) -> None:
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/show":
            body = json.loads(request.content.decode())
            if body["model"] == "small-16k":
                return httpx2.Response(
                    200,
                    json={"model_info": {"llama.context_length": 16384}, "parameters": "num_ctx 2048"},
                )
            return httpx2.Response(
                200,
                json={"model_info": {"qwen2.context_length": 131072}, "parameters": "num_ctx 4096"},
            )
        return httpx2.Response(404)

    from openai import AsyncOpenAI, DefaultAsyncHttpx2Client

    client = AsyncOpenAI(
        api_key="ollama",
        base_url="http://localhost:11434/v1",
        http_client=DefaultAsyncHttpx2Client(transport=httpx2.MockTransport(handler)),
    )
    try:
        behavior = OllamaChatBehavior(OPENAI_CHAT_PROFILES["ollama"])
        b1 = await behavior.prepare_create_body_async({"model": "qwen2.5-coder", "messages": []}, client=client)
        b2 = await behavior.prepare_create_body_async({"model": "qwen2.5-coder", "messages": []}, client=client)
        assert b1["options"]["num_ctx"] == 32768
        assert b1["keep_alive"] == "30m"
        assert b2["options"]["num_ctx"] == 32768
        assert calls.count("/api/show") == 1  # cached on second call

        # Capped at model max when max < 32768
        b_small = await behavior.prepare_create_body_async({"model": "small-16k", "messages": []}, client=client)
        assert b_small["options"]["num_ctx"] == 16384

        # OLLAMA_NUM_CTX override respected up to model_max
        monkeypatch.setenv("OLLAMA_NUM_CTX", "65536")
        b_override = await behavior.prepare_create_body_async({"model": "qwen2.5-coder", "messages": []}, client=client)
        assert b_override["options"]["num_ctx"] == 65536
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_llamacpp_behavior_queries_props_once_and_pins_id_slot() -> None:
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if request.url.path == "/props":
            return httpx2.Response(
                200,
                json={"total_slots": 4, "default_generation_settings": {"n_ctx": 32768}},
            )
        return httpx2.Response(404)

    from openai import AsyncOpenAI, DefaultAsyncHttpx2Client

    client = AsyncOpenAI(
        api_key="llamacpp",
        base_url="http://localhost:8080/v1",
        http_client=DefaultAsyncHttpx2Client(transport=httpx2.MockTransport(handler)),
    )
    try:
        behavior = LlamaCppChatBehavior(OPENAI_CHAT_PROFILES["llamacpp"])
        b1 = await behavior.prepare_create_body_async(
            {"model": "local", "messages": [{"role": "user", "content": "hi"}]},
            client=client,
            request_headers={"x-claude-code-session-id": "session-abc"},
        )
        b2 = await behavior.prepare_create_body_async(
            {"model": "local", "messages": [{"role": "user", "content": "hi"}, {"role": "user", "content": "next"}]},
            client=client,
            request_headers={"x-claude-code-session-id": "session-abc"},
        )
        assert b1["cache_prompt"] is True
        assert isinstance(b1["id_slot"], int) and 0 <= b1["id_slot"] < 4
        assert b1["id_slot"] == b2["id_slot"]
        assert calls.count("/props") == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_lmstudio_matches_requested_model_context_length() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/v0/models":
            return httpx2.Response(
                200,
                json={
                    "data": [
                        {"id": "small-4k", "state": "loaded", "loaded_context_length": 4096},
                        {"id": "big-128k", "state": "loaded", "loaded_context_length": 131072},
                    ]
                },
            )
        return httpx2.Response(404)

    from openai import AsyncOpenAI, DefaultAsyncHttpx2Client

    client = AsyncOpenAI(
        api_key="lm-studio",
        base_url="http://localhost:1234/v1",
        http_client=DefaultAsyncHttpx2Client(transport=httpx2.MockTransport(handler)),
    )
    admission = ProviderAdmissionController(provider_name="LMSTUDIO")
    provider = LMStudioProvider(
        ProviderConfig(
            api_key="lm-studio",
            base_url="http://localhost:1234/v1",
            http_read_timeout=10.0,
            http_write_timeout=10.0,
            http_connect_timeout=5.0,
            proxy=None,
            log_raw_sse_events=False,
            log_api_error_tracebacks=False,
        ),
        admission=admission,
    )
    old_client = provider._client
    provider._client = client
    try:
        assert await provider._loaded_context_length("small-4k") == 4096
        assert await provider._loaded_context_length("big-128k") == 131072
        assert await provider._loaded_context_length("SMALL-4K") == 4096
    finally:
        await old_client.close()
        await provider.cleanup()


# ---------------------------------------------------------------------------
# 6. Universal Tool Repair, Text-Channel Extractor, ThinkTagParser & Compaction
# ---------------------------------------------------------------------------


def test_repair_tool_arguments_universal_edge_cases() -> None:
    assert repair_tool_arguments("") == "{}"
    assert repair_tool_arguments("   ") == "{}"

    # json5 fallback (single quotes, unquoted keys, trailing comma, comments)
    repaired_j5 = repair_tool_arguments("{path: 'src/a.py', /* note */ limit: 5,}")
    assert json.loads(repaired_j5) == {"path": "src/a.py", "limit": 5}

    # Raw unescaped newlines inside string literal
    raw_nl = '{"old_string": "def f():\n    return 1", "new_string": "def f():\n    return 2"}'
    assert json.loads(repair_tool_arguments(raw_nl)) == {
        "old_string": "def f():\n    return 1",
        "new_string": "def f():\n    return 2",
    }

    # Nested $ref / anyOf / stringified array & object unwrapping
    schema = {
        "type": "object",
        "$defs": {
            "Item": {
                "type": "object",
                "properties": {
                    "count": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                    "enabled": {"oneOf": [{"type": "boolean"}]},
                },
            }
        },
        "properties": {
            "tags": {"type": "array", "items": {"type": "integer"}},
            "item": {"$ref": "#/$defs/Item"},
        },
    }
    raw_nested = json.dumps(
        {
            "tags": '["1", "2", "3"]',
            "item": '{"count": "42", "enabled": "true"}',
        }
    )
    assert json.loads(repair_tool_arguments(raw_nested, input_schema=schema)) == {
        "tags": [1, 2, 3],
        "item": {"count": 42, "enabled": True},
    }

    # Double-encoded JSON string and non-dict coercion fallback
    assert json.loads(repair_tool_arguments('"{ \\"ok\\": true }"')) == {"ok": True}
    assert json.loads(repair_tool_arguments("[{\"k\": 1}]")) == {"k": 1}
    assert json.loads(repair_tool_arguments("42", input_schema={"type": "object", "required": ["count"]})) == {"count": 42}


def test_text_channel_tool_call_extractor_handles_xml_mistral_and_code_fences() -> None:
    sample = (
        "Here is an example to ignore:\n"
        "```xml\n"
        '<tool_call>{"name": "Bash", "arguments": {"command": "rm -rf /"}}</tool_call>\n'
        "```\n"
        'Now running real tool: <tool_call>{"name": "Read", "arguments": {"file_path": "app.py",}}</tool_call>\n'
        'And next: [TOOL_CALLS]Edit[ARGS]{"file_path": "app.py", "old_string": "a", "new_string": "b"}'
    )
    visible, calls = extract_text_channel_tool_calls(sample, allowed_names={"Read", "Edit", "Bash"})
    assert '<tool_call>{"name": "Bash"' in visible
    assert [(c.name, json.loads(c.arguments)) for c in calls] == [
        ("Read", {"file_path": "app.py"}),
        ("Edit", {"file_path": "app.py", "old_string": "a", "new_string": "b"}),
    ]

    # Streaming chunk boundaries
    ext = TextToolCallExtractor(allowed_names={"Read"})
    events = ext.feed('Look <tool_')
    events.extend(ext.feed('call>{"name": "Read", "arguments": ""}'))
    events.extend(ext.feed('</tool_call> done'))
    events.extend(ext.flush())
    tools = [val for kind, val in events if kind == "tool"]
    assert len(tools) == 1
    assert tools[0].name == "Read" and tools[0].arguments == "{}"


def test_repair_works_across_messages_responses_and_gemini_protocols() -> None:
    # MessagesToolCallBuffer repairs empty / malformed input_json_delta
    msg_buf = MessagesToolCallBuffer()
    out: list[tuple[str, dict]] = []
    out.extend(
        ev
        for g in msg_buf.feed(
            "content_block_start",
            {"index": 0, "content_block": {"type": "tool_use", "id": "t1", "name": "Pwd", "input": {}}},
        )
        for ev in g
    )
    out.extend(ev for g in msg_buf.feed("content_block_stop", {"index": 0}) for ev in g)
    out.extend(
        ev
        for g in msg_buf.feed("message_delta", {"delta": {"stop_reason": "tool_use"}})
        for ev in g
    )
    deltas = [d for k, d in out if k == "content_block_delta"]
    assert deltas[0]["delta"]["partial_json"] == "{}"

    # ResponsesToolCallBuffer + _arguments helper
    assert responses_parse_arguments("") == {}
    resp_buf = ResponsesToolCallBuffer()
    emitted = resp_buf.feed(
        "response.output_item.done",
        {
            "output_index": 0,
            "item": {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "c_1",
                "name": "Read",
                "arguments": "{'file_path': 'x.py',}",
                "status": "completed",
            },
        },
    )
    done_item = next(
        d["item"] for group in emitted for k, d in group if k == "response.output_item.done"
    )
    assert json.loads(done_item["arguments"]) == {"file_path": "x.py"}

    # Gemini function_arguments
    assert gemini_function_arguments("") == {}
    assert gemini_function_arguments("{path: 'x.py',}") == {"path": "x.py"}


def test_think_tag_parser_code_fences_variants_and_model_gating() -> None:
    parser = ThinkTagParser()
    text = (
        "Doc:\n```xml\n<think>must stay literal</think>\n```\n"
        "<thinking>first step</thinking>"
        "<thought>second step</thought>"
        "final answer"
    )
    chunks = list(parser.feed(text))
    if (rem := parser.flush()) is not None:
        chunks.append(rem)
    thinking = "".join(c.content for c in chunks if c.type is ContentType.THINKING)
    visible = "".join(c.content for c in chunks if c.type is ContentType.TEXT)
    assert thinking == "first stepsecond step"
    assert "<think>must stay literal</think>" in visible
    assert "final answer" in visible

    disabled = ThinkTagParser(enabled=False)
    assert list(disabled.feed("<think>literal</think>"))[0].type is ContentType.TEXT

    # Gating check
    assert not _should_extract_think_tags(
        OPENAI_CHAT_PROFILES["ollama"],
        ReasoningPolicy.provider_default(),
        ProviderModelInfo("llama-non-think", supports_thinking=False, reasoning_capability=ReasoningCapability.NONE),
    )
    assert _should_extract_think_tags(
        OPENAI_CHAT_PROFILES["ollama"],
        ReasoningPolicy.provider_default(),
        ProviderModelInfo("qwen3-think", supports_thinking=True, reasoning_capability=ReasoningCapability.OPTIONAL),
    )


def test_tiered_tool_compaction_preserves_edit_uniqueness_and_bash_rules() -> None:
    edit_desc = (
        "Performs exact string replacements in files.\n\n"
        "Usage:\n"
        "- You must use your Read tool at least once in the conversation before editing.\n"
        "- The edit will FAIL if `old_string` is not unique in the file. Provide a larger string with more surrounding context to make it unique or use `replace_all`.\n"
        "- Some irrelevant stylistic note that can be safely trimmed when over budget.\n\n"
        "<example>\nold_string: a\nnew_string: b\n</example>\n\n"
        "Additional verbose narrative paragraph repeated for huge prompts " + ("x " * 150)
    )
    compacted = compact_tool_description(edit_desc)
    assert "Performs exact string replacements in files." in compacted
    assert "old_string" in compacted and "unique" in compacted
    assert "<example>" not in compacted


# ---------------------------------------------------------------------------
# 7. Admin Async Memory, SSRF Blocking, Max Body Size & Voice Pre-Download Guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ssrf_blocked_on_local_provider_probe() -> None:
    res_meta = await _check_local_provider("ollama", "http://169.254.169.254/latest", "/api/tags")
    assert res_meta["status"] == "blocked_url"
    assert res_meta["error_type"] == "ssrf_blocked"

    res_goog = await _check_local_provider("ollama", "http://metadata.google.internal", "/api/tags")
    assert res_goog["status"] == "blocked_url"

    res_scheme = await _check_local_provider("ollama", "file:///etc/passwd", "")
    assert res_scheme["status"] == "blocked_url"


def test_request_body_size_limit_middleware_rejects_oversized_payload(tmp_path: Path) -> None:
    settings = Settings(
        anthropic_api_keys="sk-ant",
        model="anthropic/claude-sonnet-4-6",
        max_request_body_bytes=1024,
    )
    requests_port = MagicMock()
    requests_port.current_settings.return_value = settings
    services = SimpleNamespace(
        requests=requests_port,
        admin=MagicMock(),
        tasks=MagicMock(),
        web_tools=MagicMock(),
        code=None,
    )
    app = create_app(cast(ApiServices, services))
    client = TestClient(app)

    resp = client.post("/v1/messages", content=b"{" + b"a" * 1200 + b"}")
    assert resp.status_code == 413


@pytest.mark.asyncio
async def test_voice_flow_rejects_oversized_file_before_download_and_whisper_auto_language() -> None:
    downloaded = False

    async def fake_download(_path: Path) -> None:
        nonlocal downloaded
        downloaded = True

    replies: list[str] = []

    async def fake_reply(text: str) -> None:
        replies.append(text)

    req = VoiceNoteRequest(
        platform="telegram",
        chat_id="1",
        user_id="1",
        message_id="10",
        raw_event=None,
        content_type="audio/ogg",
        temp_suffix=".ogg",
        status_text="Transcribing...",
        file_size=MAX_AUDIO_SIZE_BYTES + 1,
        download_to=fake_download,
        reply_text=fake_reply,
    )
    flow = VoiceNoteFlow(
        transcriber=MagicMock(),
        log_raw_messaging_content=False,
        log_api_error_tracebacks=False,
    )
    await flow.handle(
        req,
        message_handler=AsyncMock(),
        queue_send_message=AsyncMock(return_value="status-1"),
        queue_delete_messages=AsyncMock(),
    )
    assert downloaded is False
    assert replies and "too large" in replies[0].lower()

    # TranscriptionService does NOT hardcode language='en'
    fake_pipe = MagicMock(return_value={"text": "مرحبا"})
    transcriber = TranscriptionService(model="base", device="cpu")
    with (
        patch.object(transcriber, "_get_pipeline", return_value=fake_pipe),
        patch("free_claude_code.messaging.transcription._load_audio", return_value=[0.0]),
    ):
        text = transcriber._transcribe_sync(Path("dummy.ogg"))
    assert text == "مرحبا"
    assert fake_pipe.call_args.kwargs["generate_kwargs"] == {"task": "transcribe"}
