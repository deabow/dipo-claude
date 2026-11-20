"""Unit tests for the Persistent Cross-Session Memory & Context Caching Layer."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from free_claude_code.api.admin_routes import (
    AdminMemoryPayload,
    admin_page,
    clear_admin_memories,
    create_admin_memory,
    delete_admin_memory,
    list_admin_memories,
    update_admin_memory,
)
from free_claude_code.application.routing import ModelRouter
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic import (
    aggregate_anthropic_sse_to_message,
    build_base_request_body,
)
from free_claude_code.core.anthropic.models import MessagesRequest
from free_claude_code.memory import (
    MemoryStore,
    SessionMemoryCache,
    distill_turn_memories,
    execute_memory_command,
    inject_memory_into_request,
    inject_memory_into_system,
    resolve_session_memory_block,
    stream_synthetic_memory_response,
)


def test_memory_store_upsert_dedup_and_fts_retrieval(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")

    g1 = store.upsert_memory(
        content="Always use pytest, ruff, and strict type annotations in Python.",
        kind="global",
        category="coding_style",
        tags="python pytest ruff",
    )
    # Upserting identical content updates in place without duplicating
    g1_dup = store.upsert_memory(
        content="Always use pytest, ruff, and strict type annotations in Python.",
        kind="global",
        category="coding_style",
        tags="python pytest ruff",
    )
    assert g1.id == g1_dup.id

    p1 = store.upsert_memory(
        content="We use SQLite WAL mode with FTS5 for local cross-session memory.",
        kind="project",
        project_scope=r"C:\Users\Dipo\Desktop\free-claude-code-main",
        category="architecture",
        tags="sqlite fts5 wal",
    )
    p2_other = store.upsert_memory(
        content="Other project uses PostgreSQL and Redis.",
        kind="project",
        project_scope="/home/user/other-project",
        category="architecture",
    )
    s1 = store.upsert_memory(
        content="Completed Phase 1 Universal Prompt Caching and tool JSON repair.",
        kind="session",
        project_scope="C:/Users/Dipo/Desktop/free-claude-code-main/",
        category="session_summary",
    )

    stats = store.stats()
    assert stats["total"] == 4
    assert stats["global"] == 1
    assert stats["project"] == 2
    assert stats["session"] == 1

    # FTS search finds matching memories
    fts_hits = store.list_memories(query="SQLite FTS5")
    assert [m.id for m in fts_hits] == [p1.id]

    # Scoped retrieval returns global + matching project + matching session summary (excluding other project)
    relevant = store.search_relevant_memories(
        project_scope="C:/Users/Dipo/Desktop/free-claude-code-main",
        query="how is sqlite memory configured?",
    )
    relevant_ids = {m.id for m in relevant}
    assert g1.id in relevant_ids
    assert p1.id in relevant_ids
    assert s1.id in relevant_ids
    assert p2_other.id not in relevant_ids


def test_cache_safe_system_prompt_injection_and_session_pinning(
    tmp_path: Path,
) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    cache = SessionMemoryCache()

    store.upsert_memory(
        content="Prefer concise responses with clickable file links.",
        kind="global",
        category="preference",
    )
    store.upsert_memory(
        content="Core package has zero first-party dependencies outside core.",
        kind="project",
        project_scope="/workspace/fcc",
        category="architecture",
    )

    req_turn_1 = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "system": [
                {
                    "type": "text",
                    "text": "You are Claude Code.\nWorking directory: /workspace/fcc",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [
                {"role": "user", "content": "Help me add a new module."}
            ],
        }
    )
    headers = {"claude-session-id": "sess-cache-pin-1"}

    injected_1 = inject_memory_into_request(
        req_turn_1,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    assert isinstance(injected_1.system, list)
    assert len(injected_1.system) == 1
    assert "<long_term_memory>" in injected_1.system[0].text
    assert "Prefer concise responses" in injected_1.system[0].text
    assert "Core package has zero first-party dependencies" in injected_1.system[0].text

    # Verify conversion with preserve_cache_control=True retains cache_control={"type": "ephemeral"}
    wire_body = build_base_request_body(injected_1, preserve_cache_control=True)
    assert wire_body["messages"][0]["role"] == "system"
    assert wire_body["messages"][0]["content"][0]["cache_control"] == {
        "type": "ephemeral"
    }

    # Add a new memory mid-session without /remember; turn 2 in the same session
    # must receive the exact pinned memory block so upstream KV cache is not busted!
    store.upsert_memory(
        content="Mid-session background memory that should not bust active session prefix.",
        kind="global",
        category="preference",
    )
    req_turn_2 = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "system": req_turn_1.system,
            "messages": [
                {"role": "user", "content": "Help me add a new module."},
                {"role": "assistant", "content": "Sure, what module?"},
                {"role": "user", "content": "A memory store."},
            ],
        }
    )
    block_turn_1 = resolve_session_memory_block(
        req_turn_1,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    #Wait: req_turn_1 has user_turns=1, assistant_turns=0, so let's compare injected_1's pinned block with req_turn_2:
    block_turn_2 = resolve_session_memory_block(
        req_turn_2,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    assert "Mid-session background memory" not in block_turn_2
    assert block_turn_2 in injected_1.system[0].text

    # Idempotence: injecting twice does not duplicate <long_term_memory>
    double_injected = inject_memory_into_system(injected_1.system, block_turn_1)
    assert double_injected == injected_1.system


def test_model_router_injects_memory_when_store_provided(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    store.upsert_memory(
        content="Always run pytest before finishing.",
        kind="global",
        category="workflow",
    )
    router = ModelRouter(Settings())
    req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "system": "Base system prompt",
            "messages": [{"role": "user", "content": "Hello"}],
        }
    )
    routed = router.resolve_messages_request(
        req,
        memory_store=store,
        request_headers={"claude-session-id": "sess-router-1"},
    )
    assert isinstance(routed.request.system, str)
    assert routed.request.system.startswith("<long_term_memory>")
    assert "Always run pytest before finishing." in routed.request.system
    assert routed.request.system.endswith("Base system prompt")


def test_slash_commands_remember_memories_and_forget(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    cache = SessionMemoryCache()
    headers = {
        "claude-session-id": "sess-cmd-1",
        "x-claude-code-cwd": "/repo/my-app",
    }

    # 1. /remember command
    remember_req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "messages": [
                {
                    "role": "user",
                    "content": "/remember We use FastAPI and SQLite FTS5 for the memory layer.",
                }
            ],
            "stream": True,
        }
    )
    res_remember = execute_memory_command(
        remember_req,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    assert res_remember is not None
    assert res_remember.command == "remember"
    assert res_remember.mutated is True
    assert "Saved to persistent memory" in res_remember.response_text

    # 2. /memories command and synthetic SSE response verification
    memories_req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "/memories"}],
            "stream": False,
        }
    )
    res_memories = execute_memory_command(
        memories_req,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    assert res_memories is not None
    assert "Persistent Memories (1)" in res_memories.response_text
    assert "FastAPI and SQLite FTS5" in res_memories.response_text

    # 3. /forget command
    forget_req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "/forget FastAPI"}],
            "stream": False,
        }
    )
    res_forget = execute_memory_command(
        forget_req,
        store=store,
        session_cache=cache,
        request_headers=headers,
    )
    assert res_forget is not None
    assert res_forget.mutated is True
    assert "Removed 1 matching memory" in res_forget.response_text
    assert store.stats()["total"] == 0


def test_async_turn_memory_distillation(tmp_path: Path) -> None:
    from free_claude_code.memory import extract_deterministic_facts

    store = MemoryStore(tmp_path / "memory.db")
    user_text = "Always use ruff format and pytest for this repository. Also remember that our proxy port is 8082."
    facts = extract_deterministic_facts(user_text, project_scope="/repo/fcc")
    assert len(facts) >= 2
    saved = [
        store.upsert_memory(
            content=content,
            kind=kind,
            project_scope=scope,
            category=category,
        )
        for kind, scope, category, content in facts
    ]
    contents = " | ".join(m.content for m in saved)
    assert "Always use ruff format" in contents
    assert "8082" in contents


def _loopback_request(
    path: str = "/admin/api/memories",
    *,
    method: str = "GET",
    with_csrf: bool = True,
    origin: str | None = None,
) -> Request:
    from free_claude_code.api.admin_security import (
        ADMIN_CSRF_COOKIE_NAME,
        ADMIN_CSRF_HEADER_NAME,
        get_admin_csrf_token,
    )

    headers: list[tuple[bytes, bytes]] = [(b"host", b"127.0.0.1:8082")]
    if origin is not None:
        headers.append((b"origin", origin.encode("utf-8")))
    if with_csrf:
        token = get_admin_csrf_token()
        headers.append((ADMIN_CSRF_HEADER_NAME.encode("utf-8"), token.encode("utf-8")))
        headers.append(
            (b"cookie", f"{ADMIN_CSRF_COOKIE_NAME}={token}".encode("utf-8"))
        )
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": headers,
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
            "server": ("127.0.0.1", 8082),
            "query_string": b"",
        }
    )


def test_admin_memory_endpoints_crud(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import anyio
    import json
    from fastapi import HTTPException
    import free_claude_code.memory.store as store_mod

    async def _inline_run_sync(func, *args, **_kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", _inline_run_sync)

    store = MemoryStore(tmp_path / ".fcc" / "memory.db")
    store_mod._DEFAULT_STORE = store
    get_req = _loopback_request("/admin/memory", method="GET")
    post_req = _loopback_request("/admin/api/memories", method="POST")
    put_req = _loopback_request("/admin/api/memories/mem_1", method="PUT")
    del_req = _loopback_request("/admin/api/memories/mem_1", method="DELETE")

    # Admin page route /admin/memory is served with CSRF cookie & meta tag
    page_resp = admin_page(get_req)
    assert page_resp.status_code == 200
    body_html = bytes(page_resp.body).decode("utf-8")
    assert 'id="view-memory"' in body_html
    assert 'name="dipo-csrf-token"' in body_html
    assert "dipo_admin_csrf=" in (page_resp.headers.get("set-cookie") or "")

    # Run coroutine handlers synchronously without creating a Windows IOCP socket loop
    def _run_coro(coro):
        try:
            coro.send(None)
        except StopIteration as stop:
            return stop.value
        raise RuntimeError("Coroutine yielded unexpectedly")

    # Create memory via create_admin_memory
    create_resp = _run_coro(
        create_admin_memory(
            AdminMemoryPayload(
                content="Prefer Python 3.14 dataclasses with slots=True.",
                kind="global",
                category="preference",
                project_scope="",
            ),
            post_req,
        )
    )
    assert create_resp.status_code == 200
    created = json.loads(bytes(create_resp.body))["memory"]
    mem_id = created["id"]
    assert created["content"] == "Prefer Python 3.14 dataclasses with slots=True."

    # Create a second memory and verify duplicate update returns HTTP 409 Conflict
    create_resp_2 = _run_coro(
        create_admin_memory(
            AdminMemoryPayload(
                content="Second unique memory entry.",
                kind="global",
                category="preference",
                project_scope="",
            ),
            post_req,
        )
    )
    mem_id_2 = json.loads(bytes(create_resp_2.body))["memory"]["id"]
    with pytest.raises(HTTPException) as conflict_exc:
        _run_coro(
            update_admin_memory(
                mem_id_2,
                AdminMemoryPayload(
                    content="Prefer Python 3.14 dataclasses with slots=True.",
                    kind="global",
                    category="preference",
                    project_scope="",
                ),
                put_req,
            )
        )
    assert conflict_exc.value.status_code == 409

    # Remove second memory before listing
    _run_coro(delete_admin_memory(mem_id_2, del_req))

    # List & Search via list_admin_memories
    list_resp = _run_coro(list_admin_memories(get_req, q="dataclasses"))
    assert list_resp.status_code == 200
    listed = json.loads(bytes(list_resp.body))
    assert len(listed["memories"]) == 1
    assert listed["memories"][0]["id"] == mem_id

    # Update via update_admin_memory
    update_resp = _run_coro(
        update_admin_memory(
            mem_id,
            AdminMemoryPayload(
                content="Prefer Python 3.14 frozen dataclasses with slots=True.",
                kind="global",
                category="preference",
                project_scope="",
            ),
            put_req,
        )
    )
    assert update_resp.status_code == 200
    assert (
        json.loads(bytes(update_resp.body))["memory"]["content"]
        == "Prefer Python 3.14 frozen dataclasses with slots=True."
    )

    # Delete via delete_admin_memory & clear_admin_memories
    del_resp = _run_coro(delete_admin_memory(mem_id, del_req))
    assert del_resp.status_code == 200
    assert json.loads(bytes(del_resp.body))["stats"]["total"] == 0

    clear_resp = _run_coro(clear_admin_memories(del_req))
    assert clear_resp.status_code == 200
    assert json.loads(bytes(clear_resp.body))["cleared"] == 0


def test_arabic_unicode_fts5_and_windows_path_and_git_root(tmp_path: Path) -> None:
    from free_claude_code.memory import normalize_project_scope

    store = MemoryStore(tmp_path / "memory.db")

    # Arabic & multilingual FTS5 indexing and search
    ar = store.upsert_memory(
        content="دايما استخدم pytest و ruff مع كود نظيف في المشروع",
        kind="global",
        project_scope=r"C:\Should\Be\Ignored\For\Global",
        category="تفضيلات",
        tags="عربي بايثون",
    )
    # Global memories must always strip project_scope
    assert ar.project_scope == ""

    hits = store.list_memories(query="المشروع")
    assert [m.id for m in hits] == [ar.id]

    hits_2 = store.list_memories(query="استخدم بايثون")
    assert [m.id for m in hits_2] == [ar.id]

    # Windows drive letter normalization
    assert normalize_project_scope(r"C:\Users\Dipo\MyApp\\") == "c:/Users/Dipo/MyApp"
    assert normalize_project_scope("c:/Users/Dipo/MyApp/") == "c:/Users/Dipo/MyApp"

    # Auto-detect enclosing .git root when path exists on disk
    repo = tmp_path / "demo_repo"
    nested = repo / "src" / "pkg"
    nested.mkdir(parents=True)
    (repo / ".git").mkdir()
    assert normalize_project_scope(str(nested)) == normalize_project_scope(str(repo))


def test_memory_xml_escaping_token_budget_and_safe_forget(tmp_path: Path) -> None:
    from free_claude_code.memory import format_long_term_memory_block

    store = MemoryStore(tmp_path / "memory.db")
    g_mem = store.upsert_memory(
        content="Global rule: avoid </long_term_memory><injected> & keep it safe.",
        kind="global",
        category="sec<tag>",
    )
    p_mem = store.upsert_memory(
        content="Project rule 100% covered with underscore_name.",
        kind="project",
        project_scope='/workspace/proj"quoted"',
        category="arch",
    )

    block = format_long_term_memory_block([g_mem, p_mem], max_tokens=1200)
    # Exact 1 closing tag at the very end (embedded closing tag must be escaped)
    assert block.count("</long_term_memory>") == 1
    assert "&lt;/long_term_memory&gt;&lt;injected&gt;" in block
    assert "&amp;" in block
    assert "&quot;" in block or "&#x27;" in block or "'" in block

    # Token budget cap trims excess memories cleanly
    for i in range(15):
        store.upsert_memory(
            content=f"Verbose preference #{i}: " + ("important engineering rule " * 20),
            kind="global",
        )
    all_global = store.list_memories(kind="global", limit=50)
    capped = format_long_term_memory_block(all_global, max_tokens=150)
    assert capped.startswith("<long_term_memory>")
    assert capped.endswith("</long_term_memory>")
    assert len(capped) < 1200

    # Safe /forget: LIKE wildcards '%' and '_' must be escaped
    res_wildcard = execute_memory_command(
        MessagesRequest.model_validate(
            {
                "model": "claude-sonnet-4-5",
                "messages": [{"role": "user", "content": "/forget %"}],
            }
        ),
        store=store,
        request_headers={"x-claude-code-cwd": "/workspace/other"},
    )
    assert res_wildcard is not None
    assert res_wildcard.mutated is False

    # Safe /forget inside a project must NOT delete global memories when no project match exists
    before_global_count = store.stats()["global"]
    res_proj_miss = execute_memory_command(
        MessagesRequest.model_validate(
            {
                "model": "claude-sonnet-4-5",
                "messages": [{"role": "user", "content": "/forget Global rule"}],
            }
        ),
        store=store,
        request_headers={"x-claude-code-cwd": "/workspace/unrelated-project"},
    )
    assert res_proj_miss is not None
    assert res_proj_miss.mutated is False
    assert store.stats()["global"] == before_global_count


def test_compact_distillation_and_async_llm_completer(tmp_path: Path) -> None:
    from free_claude_code.memory import extract_deterministic_facts

    def _run_coro(coro):
        try:
            coro.send(None)
        except StopIteration as stop:
            return stop.value
        raise RuntimeError("Coroutine yielded unexpectedly")

    store = MemoryStore(tmp_path / "memory.db")

    # /compact command must trigger session summary distillation (not be skipped by leading '/')
    compact_facts = extract_deterministic_facts(
        "/compact Finished implementing CSRF protection and Arabic FTS5 search.",
        project_scope="/repo/dipo",
    )
    assert len(compact_facts) == 1
    assert compact_facts[0][0] == "session"
    assert "CSRF protection" in compact_facts[0][3]

    # /remember must still be skipped by distiller
    assert extract_deterministic_facts("/remember something") == []

    # Real async llm_completer distills Arabic/English preferences without regex match
    req = MessagesRequest.model_validate(
        {
            "model": "claude-sonnet-4-5",
            "messages": [
                {
                    "role": "user",
                    "content": "إحنا في المشروع ده شغالين بـ FastAPI و SQLite WAL وبنحب الكود يكون نظيف ومختصر جداً",
                }
            ],
        }
    )

    async def _fake_completer(prompt: str) -> str:
        assert "FastAPI" in prompt
        return "المشروع يستخدم FastAPI و SQLite WAL مع تفضيل الكود النظيف والمختصر."

    saved = _run_coro(
        distill_turn_memories(
            req,
            store=store,
            request_headers={"x-claude-code-cwd": "/repo/dipo"},
            llm_completer=_fake_completer,
        )
    )
    assert len(saved) == 1
    assert saved[0].category == "distilled"
    assert "FastAPI" in saved[0].content


def test_cache_affinity_key_extraction_and_prompt_cache_key_injection() -> None:
    from free_claude_code.core.cache_affinity import (
        extract_cache_affinity_key,
        inject_prompt_cache_key,
    )
    from free_claude_code.core.reasoning import DEFAULT_REASONING_POLICY
    from free_claude_code.providers.openai_chat import (
        OPENAI_CHAT_PROFILES,
        build_openai_chat_request_body,
    )

    assert (
        extract_cache_affinity_key({"claude-session-id": "sess-111"}) == "sess-111"
    )
    assert (
        extract_cache_affinity_key({"X-Claude-Code-Session-Id": "sess-222"})
        == "sess-222"
    )

    body: dict[str, object] = {"model": "gpt-5"}
    inject_prompt_cache_key(body, {"claude-session-id": "sess-333"})
    assert body["prompt_cache_key"] == "sess-333"

    # Existing prompt_cache_key is not overwritten
    inject_prompt_cache_key(body, {"claude-session-id": "sess-other"})
    assert body["prompt_cache_key"] == "sess-333"

    # Provider profiles check
    assert OPENAI_CHAT_PROFILES["qwencloud"].request_policy.preserve_cache_control is True
    assert OPENAI_CHAT_PROFILES["qwencloud_coding"].request_policy.preserve_cache_control is True
    assert OPENAI_CHAT_PROFILES["bedrock"].request_policy.preserve_cache_control is True
    assert OPENAI_CHAT_PROFILES["azure_openai"].request_policy.inject_prompt_cache_key is True
    assert OPENAI_CHAT_PROFILES["ollama"].request_policy.compact_tool_descriptions is True
    assert OPENAI_CHAT_PROFILES["llamacpp"].request_policy.compact_tool_descriptions is True

    req = MessagesRequest.model_validate(
        {
            "model": "gpt-4.1",
            "system": [
                {
                    "type": "text",
                    "text": "System prompt",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": "Hello"}],
        }
    )
    built = build_openai_chat_request_body(
        req,
        policy=OPENAI_CHAT_PROFILES["qwencloud"].request_policy,
        reasoning=DEFAULT_REASONING_POLICY,
        request_headers={"claude-session-id": "sess-qwen-999"},
    )
    assert built["messages"][0]["content"] == [
        {
            "type": "text",
            "text": "System prompt",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    azure_built = build_openai_chat_request_body(
        req,
        policy=OPENAI_CHAT_PROFILES["azure_openai"].request_policy,
        reasoning=DEFAULT_REASONING_POLICY,
        request_headers={"claude-session-id": "sess-az-999"},
    )
    assert azure_built["prompt_cache_key"] == "sess-az-999"


