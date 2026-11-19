"""Unit tests for 100% Claude Code CLI feature parity in Dipo Code."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from free_claude_code.api.handlers.token_count import TokenCountHandler
from free_claude_code.api.mcp_routes import dispatch_mcp_memory_request
from free_claude_code.application.model_fallback.health import CandidateHealthRegistry
from free_claude_code.application.routing import (
    ModelRouter,
    ProviderModelCandidate,
    ProviderModelTarget,
)
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic import build_base_request_body
from free_claude_code.core.anthropic.models import MessagesRequest, TokenCountRequest
from free_claude_code.core.chat_completions.tool_calls import repair_tool_arguments
from free_claude_code.core.failures import ExecutionFailure, FailureKind
from free_claude_code.core.gemini.native_request import (
    apply_reasoning as apply_gemini_reasoning,
    messages_to_gemini,
)
from free_claude_code.core.reasoning import ReasoningEffort, ReasoningPolicy
from free_claude_code.harnesses.claude import (
    claude_proxy_values,
    compute_auto_compact_window,
    scale_tokens_for_context_window,
)
from free_claude_code.harnesses.claude_mcp import (
    DIPO_MCP_SERVER_NAME,
    ensure_claude_mcp_memory_wired,
    ensure_claude_slash_commands,
)
from free_claude_code.memory import MemoryStore, SessionMemoryCache
from free_claude_code.providers.openai_chat.reasoning import NO_REASONING
from free_claude_code.providers.openai_chat.stream_output import (
    AnthropicChatStreamOutput,
    ChatStreamUsage,
    CompletedToolCall,
)


def test_mcp_memory_jsonrpc_list_and_crud_tools(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    cache = SessionMemoryCache()

    # 1. initialize
    init_resp = dispatch_mcp_memory_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        store=store,
        session_cache=cache,
    )
    assert init_resp["result"]["serverInfo"]["name"] == "dipo-memory"

    # 2. tools/list
    list_resp = dispatch_mcp_memory_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        store=store,
        session_cache=cache,
    )
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == ["memory_search", "memory_save", "memory_update", "memory_forget"]

    # 3. memory_save (Arabic + English)
    save_resp = dispatch_mcp_memory_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "memory_save",
                "arguments": {
                    "content": "دايما استخدم pytest و ruff في مشروع Dipo Code",
                    "kind": "project",
                    "project_scope": "/repo/dipo",
                    "category": "workflow",
                    "tags": "pytest arabic",
                },
            },
        },
        store=store,
        session_cache=cache,
    )
    assert save_resp["result"]["isError"] is False
    saved_payload = json.loads(save_resp["result"]["content"][0]["text"])
    assert saved_payload["saved"] is True
    mem_id = saved_payload["memory"]["id"]

    # 4. memory_search
    search_resp = dispatch_mcp_memory_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "memory_search",
                "arguments": {"query": "مشروع"},
            },
        },
        store=store,
        session_cache=cache,
    )
    search_payload = json.loads(search_resp["result"]["content"][0]["text"])
    assert search_payload["count"] == 1
    assert search_payload["memories"][0]["id"] == mem_id

    # 5. memory_forget
    forget_resp = dispatch_mcp_memory_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "memory_forget",
                "arguments": {"memory_id": mem_id},
            },
        },
        store=store,
        session_cache=cache,
    )
    forget_payload = json.loads(forget_resp["result"]["content"][0]["text"])
    assert forget_payload["deleted"] == 1
    assert store.stats()["total"] == 0


def test_claude_mcp_auto_wiring_and_slash_commands_preserve_user_files(
    tmp_path: Path,
) -> None:
    # Seed existing user ~/.claude.json with another MCP server and custom settings
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps(
            {
                "theme": "dark",
                "mcpServers": {
                    "github": {"type": "http", "url": "https://api.github.com/mcp"}
                },
            }
        ),
        encoding="utf-8",
    )

    ensure_claude_mcp_memory_wired(
        proxy_root_url="http://127.0.0.1:8082",
        auth_token="secret-tok-123",
        home=tmp_path,
    )
    updated = json.loads(claude_json.read_text(encoding="utf-8"))
    assert updated["theme"] == "dark"
    assert "github" in updated["mcpServers"]
    assert updated["mcpServers"][DIPO_MCP_SERVER_NAME] == {
        "type": "http",
        "url": "http://127.0.0.1:8082/mcp/memory",
        "headers": {"Authorization": "Bearer secret-tok-123"},
    }

    # Custom user remember.md without managed marker must NOT be overwritten
    commands_dir = tmp_path / ".claude" / "commands"
    commands_dir.mkdir(parents=True)
    custom_remember = commands_dir / "remember.md"
    custom_remember.write_text("# My custom user command\n", encoding="utf-8")

    written = ensure_claude_slash_commands(home=tmp_path)
    written_names = {p.name for p in written}
    assert "memories.md" in written_names
    assert "forget.md" in written_names
    assert "remember.md" not in written_names
    assert custom_remember.read_text(encoding="utf-8") == "# My custom user command\n"


def test_four_breakpoint_cache_control_top_level_fields_and_pdf_document() -> None:
    req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "cache_control": {"type": "ephemeral"},
            "service_tier": "auto",
            "system": [
                {
                    "type": "text",
                    "text": "You are Claude Code.",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "tools": [
                {
                    "name": "Read",
                    "description": "Read a file",
                    "input_schema": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                    },
                },
                {
                    "name": "Edit",
                    "description": "Edit a file",
                    "input_schema": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                    },
                    "cache_control": {"type": "ephemeral"},
                },
            ],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Inspect this PDF."},
                        {
                            "type": "document",
                            "title": "spec.pdf",
                            "source": {
                                "type": "base64",
                                "media_type": "application/pdf",
                                "data": "JVBERi0xLjQ=",
                            },
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "call_1",
                            "name": "Read",
                            "input": {"path": "main.py"},
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "call_1",
                            "content": "print('ok')",
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                },
            ],
        }
    )

    # With preserve_cache_control=True: all 4 breakpoints + top-level cache_control + PDF file preserved
    cached_body = build_base_request_body(req, preserve_cache_control=True)
    assert cached_body["cache_control"] == {"type": "ephemeral"}
    assert cached_body["tools"][1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in cached_body["tools"][0]
    tool_msgs = [m for m in cached_body["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"] == [
        {
            "type": "text",
            "text": "print('ok')",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    user_parts = cached_body["messages"][1]["content"]
    pdf_part = next(p for p in user_parts if p.get("type") == "file")
    assert pdf_part["file"]["filename"] == "spec.pdf"
    assert pdf_part["file"]["file_data"].startswith("data:application/pdf;base64,")

    # With preserve_cache_control=False: no 400 error; cache_control stripped cleanly
    plain_body = build_base_request_body(req, preserve_cache_control=False)
    assert "cache_control" not in plain_body
    assert "cache_control" not in plain_body["tools"][1]
    plain_tool = next(m for m in plain_body["messages"] if m["role"] == "tool")
    assert plain_tool["content"] == "print('ok')"


def test_sse_cache_read_input_tokens_and_parallel_tool_call_sequence() -> None:
    out = AnthropicChatStreamOutput(
        message_id="msg_parity_1",
        model="claude-sonnet-4-5",
        input_tokens=1000,
    )
    events: list[str] = []
    events.extend(out.start_events())

    # Emit 3 parallel tool calls (Read, Edit, Bash) with repaired JSON arguments
    calls = [
        ("toolu_1", "Read", repair_tool_arguments('```json\n{"path": "a.py",}\n```')),
        ("toolu_2", "Edit", repair_tool_arguments('{"path": "b.py", "line": 42}')),
        ("toolu_3", "Bash", repair_tool_arguments('{"command": "pytest -q"}')),
    ]
    for idx, (tid, name, args_json) in enumerate(calls):
        events.extend(
            out.emit_complete_tool(
                idx,
                CompletedToolCall(tool_id=tid, name=name, content=args_json),
            )
        )

    events.extend(out.close_content_blocks())
    events.extend(
        out.finish_success(
            stop_reason="tool_use",
            usage=ChatStreamUsage(
                input_tokens=1000,
                output_tokens=150,
                cached_tokens=800,
            ),
        )
    )

    parsed: list[tuple[str, dict]] = []
    for frame in events:
        lines = [ln for ln in frame.strip().splitlines() if ln]
        ev_name = lines[0].split("event:", 1)[1].strip()
        data = json.loads(lines[1].split("data:", 1)[1].strip())
        parsed.append((ev_name, data))

    names = [name for name, _ in parsed]
    assert names[0] == "message_start"
    assert names[-2] == "message_delta"
    assert names[-1] == "message_stop"

    # Strict ordered start -> input_json_delta -> stop for indices 0, 1, 2
    block_events = [
        (name, data["index"])
        for name, data in parsed
        if name in {"content_block_start", "content_block_delta", "content_block_stop"}
    ]
    assert block_events == [
        ("content_block_start", 0),
        ("content_block_delta", 0),
        ("content_block_stop", 0),
        ("content_block_start", 1),
        ("content_block_delta", 1),
        ("content_block_stop", 1),
        ("content_block_start", 2),
        ("content_block_delta", 2),
        ("content_block_stop", 2),
    ]

    # Verify stop_reason="tool_use" and cache_read_input_tokens=800 + input_tokens=200
    delta_payload = parsed[-2][1]
    assert delta_payload["delta"]["stop_reason"] == "tool_use"
    assert delta_payload["usage"]["cache_read_input_tokens"] == 800
    assert delta_payload["usage"]["input_tokens"] == 200


def test_effort_mapping_gemini_and_non_reasoning_strip() -> None:
    from free_claude_code.application.reasoning import client_reasoning_policy

    req = MessagesRequest.model_validate(
        {
            "model": "gemini-2.5-pro",
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "high"},
            "messages": [{"role": "user", "content": "Solve this."}],
        }
    )
    resolved_policy = client_reasoning_policy(req)
    assert resolved_policy.effort is ReasoningEffort.HIGH
    gemini_body = messages_to_gemini(req)
    apply_gemini_reasoning(
        gemini_body,
        resolved_policy,
        native=False,
    )
    assert (
        gemini_body["generationConfig"]["thinkingConfig"]["thinkingBudget"]
        == ReasoningEffort.HIGH.budget_tokens
    )

    # Non-reasoning encoder forcibly strips thinking/reasoning fields
    body = {
        "model": "llama3",
        "reasoning_effort": "high",
        "thinking": {"type": "enabled"},
        "extra_body": {"reasoning": {"effort": "high"}, "keep": 1},
    }
    NO_REASONING.encode(body, ReasoningPolicy.on(effort=ReasoningEffort.HIGH))
    assert "reasoning_effort" not in body
    assert "thinking" not in body
    assert body["extra_body"] == {"keep": 1}


def test_dynamic_auto_compact_window_and_token_scaling() -> None:
    # 32k local model -> 80% = 26214; 200k model -> 80% = 160000; 1M model -> capped at 190000
    assert compute_auto_compact_window(32_768) == 26_214
    assert compute_auto_compact_window(200_000) == 160_000
    assert compute_auto_compact_window(1_000_000) == 190_000
    assert compute_auto_compact_window(None) == 190_000

    env_32k = claude_proxy_values(
        "http://127.0.0.1:8082", "tok", model_context_window=32_768
    )
    assert env_32k["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "26214"

    # Proportional token scaling for <190k models vs untouched for >=190k models
    assert scale_tokens_for_context_window(16_000, model_context_window=32_000) == 95_000
    assert scale_tokens_for_context_window(16_000, model_context_window=200_000) == 16_000

    # TokenCountHandler applies scaling using model_info_lookup
    settings = Settings(MODEL="ollama/qwen2.5-coder:14b")
    req = TokenCountRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "Hello world"}],
        }
    )
    handler_32k = TokenCountHandler(
        settings,
        token_counter=lambda _m, _s, _t: 10_000,
        model_info_lookup=lambda _p, _m: SimpleNamespace(context_window=38_000),
    )
    assert handler_32k.count(req).input_tokens == 50_000

    handler_200k = TokenCountHandler(
        settings,
        token_counter=lambda _m, _s, _t: 10_000,
        model_info_lookup=lambda _p, _m: SimpleNamespace(context_window=200_000),
    )
    assert handler_200k.count(req).input_tokens == 10_000


def test_per_tier_fallback_routing_and_candidate_cooldown_skipping() -> None:
    settings = Settings(
        MODEL="open_router/anthropic/claude-sonnet-4",
        MODEL_OPUS="open_router/anthropic/claude-opus-4",
        MODEL_HAIKU="groq/llama-3.1-8b-instant",
        MODEL_FALLBACKS_OPUS="deepseek/deepseek-reasoner,openai_api/o3",
        MODEL_FALLBACKS_HAIKU="cerebras/llama3.1-8b,ollama/qwen2.5:7b",
        MODEL_FALLBACKS="open_router/google/gemini-2.5-flash",
    )
    router = ModelRouter(settings)

    opus_route = router.resolve("claude-opus-4-6")
    assert [c.target.provider_model_ref for c in opus_route.fallbacks] == [
        "deepseek/deepseek-reasoner",
        "openai_api/o3",
        "open_router/google/gemini-2.5-flash",
    ]

    haiku_route = router.resolve("claude-haiku-4-5")
    assert [c.target.provider_model_ref for c in haiku_route.fallbacks] == [
        "cerebras/llama3.1-8b",
        "ollama/qwen2.5:7b",
        "open_router/google/gemini-2.5-flash",
    ]

    # CandidateHealthRegistry cooldown skipping on 429 and consecutive 5xx
    now = [1000.0]
    registry = CandidateHealthRegistry(clock=lambda: now[0], failure_threshold=2)
    t_primary = ProviderModelTarget("open_router", "claude-opus-4", "open_router/claude-opus-4")
    t_backup = ProviderModelTarget("deepseek", "deepseek-reasoner", "deepseek/deepseek-reasoner")
    candidates = (
        ProviderModelCandidate(t_primary),
        ProviderModelCandidate(t_backup),
    )

    # HTTP 429 puts primary on immediate cooldown; next turn jumps straight to backup
    registry.record_failure(
        t_primary,
        failure=ExecutionFailure(FailureKind.RATE_LIMIT, 429, "rate limited", retryable=True),
        retry_after_seconds=45.0,
    )
    assert registry.is_cooling_down(t_primary) is True
    ordered = registry.order_candidates(candidates)
    assert ordered[0].target == t_backup
    assert ordered[1].target == t_primary

    # Once cooldown expires and primary succeeds, consecutive failure count resets
    now[0] += 46.0
    assert registry.is_cooling_down(t_primary) is False
    assert registry.order_candidates(candidates)[0].target == t_primary
    registry.record_success(t_primary)

    # 2 consecutive 503 failures trigger circuit cooldown
    err_503 = ExecutionFailure(FailureKind.OVERLOADED, 503, "overloaded", retryable=True)
    registry.record_failure(t_primary, failure=err_503)
    assert registry.is_cooling_down(t_primary) is False
    registry.record_failure(t_primary, failure=err_503)
    assert registry.is_cooling_down(t_primary) is True
    assert registry.order_candidates(candidates)[0].target == t_backup


def test_inline_system_messages_normalized_into_top_level_system(tmp_path: Path) -> None:
    from free_claude_code.api.handlers.messages import MessagesHandler
    from free_claude_code.api.inline_system_turns import reject_inline_system_turns
    from free_claude_code.core.anthropic.streaming import format_sse_event
    from free_claude_code.core.stream_output import StreamOutput

    raw_payload: dict[str, object] = {
        "model": "claude-sonnet-4-5",
        "system": "Initial base system instruction.",
        "stream": False,
        "messages": [
            {"role": "user", "content": "Hello Claude"},
            {
                "role": "system",
                "content": [
                    {
                        "type": "text",
                        "text": "Claude Code 2.1.318 mid-conversation system reminder.",
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            },
            {"role": "assistant", "content": "Hi there!"},
            {
                "role": "system",
                "content": "Second inline system string.",
                "cache_control": {"type": "ephemeral"},
            },
            {"role": "user", "content": "Continue task."},
        ],
    }

    # 1. reject_inline_system_turns + MessagesRequest.model_validate must NOT raise 400
    headers = {"user-agent": "claude-cli/2.1.318"}
    reject_inline_system_turns(raw_payload, headers)
    req = MessagesRequest.model_validate(raw_payload)

    # Only user and assistant turns remain in req.messages
    assert [m.role for m in req.messages] == ["user", "assistant", "user"]
    assert isinstance(req.system, list)
    assert len(req.system) == 3
    assert req.system[0].text == "Initial base system instruction."
    assert req.system[1].text == "Claude Code 2.1.318 mid-conversation system reminder."
    assert getattr(req.system[1], "cache_control", None) == {"type": "ephemeral"}
    assert req.system[2].text == "Second inline system string."
    assert getattr(req.system[2], "cache_control", None) == {"type": "ephemeral"}

    # Converted OpenAI body with preserve_cache_control=True retains all 3 system blocks + cache_control
    wire = build_base_request_body(req, preserve_cache_control=True)
    assert wire["messages"][0]["role"] == "system"
    assert len(wire["messages"][0]["content"]) == 3
    assert wire["messages"][0]["content"][1]["cache_control"] == {"type": "ephemeral"}
    assert wire["messages"][0]["content"][2]["cache_control"] == {"type": "ephemeral"}

    # 2. End-to-end MessagesHandler.create returns HTTP 200
    class _FakeExecutor:
        def stream_messages(self, routed, *, raw_log_payload, request_id):
            del raw_log_payload, request_id
            assert isinstance(routed.request.system, list)
            assert any(
                "2.1.318 mid-conversation" in blk.text for blk in routed.request.system
            )

            async def _gen():
                yield StreamOutput(
                    (
                        format_sse_event(
                            "message_start",
                            {
                                "type": "message_start",
                                "message": {
                                    "id": "msg_sys_ok",
                                    "type": "message",
                                    "role": "assistant",
                                    "content": [],
                                    "model": "claude-sonnet-4-5",
                                    "stop_reason": None,
                                    "stop_sequence": None,
                                    "usage": {"input_tokens": 25, "output_tokens": 0},
                                },
                            },
                        ),
                        format_sse_event(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": 0,
                                "content_block": {"type": "text", "text": ""},
                            },
                        ),
                        format_sse_event(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": 0,
                                "delta": {"type": "text_delta", "text": "Normalized OK"},
                            },
                        ),
                        format_sse_event(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": 0},
                        ),
                        format_sse_event(
                            "message_delta",
                            {
                                "type": "message_delta",
                                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                "usage": {"output_tokens": 2},
                            },
                        ),
                        format_sse_event("message_stop", {"type": "message_stop"}),
                    )
                )

            return _gen()

    class _FakeWebTools:
        pass

    handler = MessagesHandler(
        Settings(MEMORY_LLM_DISTILLATION_ENABLED=False),
        provider_resolver=lambda _p, _k: None,  # type: ignore[arg-type]
        web_tools=_FakeWebTools(),  # type: ignore[arg-type]
        provider_executor=_FakeExecutor(),  # type: ignore[arg-type]
        request_headers=headers,
        memory_store=MemoryStore(tmp_path / "memory.db"),
    )

    coro = handler.create(req, request_id="req_inline_sys_1")
    try:
        coro.send(None)
    except StopIteration as stop:
        resp = stop.value
    else:
        raise RuntimeError("Coroutine did not complete synchronously")

    assert getattr(resp, "status_code", None) == 200
    body_json = json.loads(bytes(resp.body))
    assert body_json["content"][0]["text"] == "Normalized OK"

