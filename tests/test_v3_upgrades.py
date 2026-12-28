"""Comprehensive tests for Dipo Code v3.0 upgrades."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from free_claude_code.api.mcp_routes import dispatch_mcp_codebase_request
from free_claude_code.application.routing import ModelRouter
from free_claude_code.application.smart_router import (
    KeyPoolRotator,
    assess_messages_complexity,
    get_default_key_rotator,
)
from free_claude_code.checkpoints import (
    create_checkpoint,
    diff_checkpoint,
    list_checkpoints,
    restore_checkpoint,
)
from free_claude_code.codebase import (
    build_repo_map,
    file_outline,
    find_symbol,
    search_code,
)
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic import MessagesRequest
from free_claude_code.core.context_hygiene import apply_context_hygiene
from free_claude_code.harnesses.claude_mcp import (
    DIPO_CODEBASE_MCP_SERVER_NAME,
    DIPO_MCP_SERVER_NAME,
    ensure_claude_mcp_memory_wired,
    ensure_claude_slash_commands,
)
from free_claude_code.memory.store import MemoryStore
from free_claude_code.telemetry import TelemetryStore, estimate_request_cost


def test_telemetry_pricing_analytics_and_budget_guard(tmp_path: Path) -> None:
    cost, saved = estimate_request_cost(
        provider_id="anthropic",
        model="claude-sonnet-4-20250514",
        input_tokens=10_000,
        output_tokens=2_000,
        cache_read_tokens=100_000,
    )
    assert cost > 0
    assert saved > 0

    local_cost, local_saved = estimate_request_cost(
        provider_id="ollama",
        model="qwen3-coder:32b",
        input_tokens=50_000,
        output_tokens=4_000,
    )
    assert local_cost == 0.0
    assert local_saved == 0.0

    store = TelemetryStore(db_path=tmp_path / "telemetry.db")
    store.record(
        request_id="req-1",
        wire_api="messages",
        provider_id="anthropic",
        model="claude-sonnet-4-20250514",
        api_key_number=2,
        status_code=200,
        outcome="success",
        duration_ms=420.5,
        input_tokens=10_000,
        output_tokens=2_000,
        cache_read_tokens=90_000,
        pruned_tokens=1_500,
        routed_tier="heavy",
        routing_reason="smart:heavy_intent",
    )
    summary = store.summary(hours=24)
    assert summary["total_requests"] == 1
    assert summary["cache_hit_pct"] == 90.0
    assert summary["pruned_tokens"] == 1_500
    assert summary["cache_savings_usd"] > 0

    providers = store.provider_breakdown(hours=24)
    assert len(providers) == 1
    assert providers[0]["provider_id"] == "anthropic"

    recent = store.recent_events(limit=10)
    assert len(recent) == 1
    assert recent[0]["api_key_number"] == 2

    budget = store.check_budget(daily_budget_usd=0.0001, monthly_budget_usd=100.0)
    assert budget["daily_exceeded"] is True
    assert budget["exceeded"] is True

    cleared = store.clear()
    assert cleared == 1
    assert store.summary(hours=24)["total_requests"] == 0


def test_auto_multi_key_pool_rotation() -> None:
    rotator = KeyPoolRotator()
    assert rotator.rotated_key_numbers("groq", 3) == (1, 2, 3)
    assert rotator.rotated_key_numbers("groq", 3) == (2, 3, 1)
    assert rotator.rotated_key_numbers("groq", 3) == (3, 1, 2)

    get_default_key_rotator().reset()
    settings = Settings(
        MODEL="groq/llama-3.3-70b-versatile",
        GROQ_API_KEY=["gsk_key_one", "gsk_key_two", "gsk_key_three"],
        AUTO_KEY_ROTATION_ENABLED=True,
    )
    router = ModelRouter(settings)
    r1 = router.resolve("claude-sonnet-4-5")
    r2 = router.resolve("claude-sonnet-4-5")
    assert r1.primary.api_key_number == 1
    assert [c.target.api_key_number for c in r1.fallbacks[:2]] == [2, 3]
    assert r2.primary.api_key_number == 2
    assert [c.target.api_key_number for c in r2.fallbacks[:2]] == [3, 1]


def test_smart_complexity_router() -> None:
    light_req = MessagesRequest(
        model="claude-sonnet-4-5",
        max_tokens=256,
        messages=[{"role": "user", "content": "Write a git commit message for this typo"}],
    )
    assert assess_messages_complexity(light_req).tier == "light"

    heavy_req = MessagesRequest(
        model="claude-sonnet-4-5",
        max_tokens=4096,
        messages=[
            {
                "role": "user",
                "content": (
                    "Refactor our distributed architecture to fix a race condition "
                    "and memory leak shown in this traceback:\n```python\n"
                    + ("x = 1\n" * 120)
                    + "```"
                ),
            }
        ],
    )
    assert assess_messages_complexity(heavy_req).tier == "heavy"


def test_context_hygiene_prunes_stale_and_deduplicates() -> None:
    giant_output = "A" * 10_000
    repeated_output = "Repeated file content line.\n" * 60
    messages = [
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": giant_output}],
        },
        {"role": "assistant", "content": "Analyzed giant output."},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t2", "content": repeated_output}],
        },
        {"role": "assistant", "content": "Read file first time."},
        # Recent turns (kept intact)
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t3", "content": repeated_output}],
        },
        {"role": "assistant", "content": "Read file second time."},
        {"role": "user", "content": "Now fix the bug."},
        {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": "Run tests."},
        {"role": "assistant", "content": "Done."},
    ]
    req = MessagesRequest(
        model="claude-sonnet-4-5",
        max_tokens=1024,
        system="Keep system prompt completely untouched.",
        messages=messages,
    )
    cleaned, stats = apply_context_hygiene(
        req, enabled=True, keep_recent_turns=6, tool_char_limit=2000
    )
    assert cleaned.system == "Keep system prompt completely untouched."
    assert stats.pruned_blocks == 1
    assert stats.deduped_blocks == 1
    assert stats.pruned_tokens_est > 1500
    # Recent turn's repeated output must remain untouched!
    assert cleaned.messages[4].content[0].content == repeated_output


def test_codebase_intelligence_and_mcp_dispatch(tmp_path: Path) -> None:
    src = tmp_path / "app.py"
    src.write_text(
        "class PaymentService:\n"
        "    def charge_card(self, amount: int) -> bool:\n"
        "        return amount > 0\n\n"
        "def helper_fn() -> str:\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    repo_map = build_repo_map(tmp_path)
    assert repo_map["total_code_files"] == 1
    assert "PaymentService.charge_card" in repo_map["summary"]

    syms = find_symbol("charge_card", tmp_path)
    assert len(syms) == 1
    assert syms[0]["parent"] == "PaymentService"

    hits = search_code("amount > 0", tmp_path)
    assert len(hits) == 1 and hits[0]["line"] == 3

    outline = file_outline(src)
    assert outline["symbol_count"] == 3

    # Verify JSON-RPC 2.0 MCP /mcp/codebase dispatch
    list_res = dispatch_mcp_codebase_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    tool_names = {t["name"] for t in list_res["result"]["tools"]}
    assert {"codebase_repo_map", "codebase_find_symbol", "checkpoint_create", "checkpoint_restore"} <= tool_names

    call_res = dispatch_mcp_codebase_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "codebase_find_symbol",
                "arguments": {"query": "helper_fn", "path": str(tmp_path)},
            },
        }
    )
    parsed = json.loads(call_res["result"]["content"][0]["text"])
    assert parsed["count"] == 1


def test_git_shadow_checkpoints_lifecycle(tmp_path: Path) -> None:
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    _git("init")
    _git("config", "user.email", "dipo@example.com")
    _git("config", "user.name", "Dipo")
    target = tmp_path / "main.py"
    target.write_text("x = 1\n", encoding="utf-8")
    _git("add", "main.py")
    _git("commit", "-m", "initial")

    # Modify file and create shadow checkpoint
    target.write_text("x = 2\n", encoding="utf-8")
    cp = create_checkpoint(tmp_path, label="before-refactor")
    assert cp.dirty is True
    assert "main.py" in cp.changed_files

    listed = list_checkpoints(tmp_path)
    assert any(item["checkpoint_id"] == cp.checkpoint_id for item in listed)

    # Break file further, inspect diff, then restore!
    target.write_text("x = 999\n", encoding="utf-8")
    diff_info = diff_checkpoint(tmp_path, cp.checkpoint_id)
    assert "x = 999" in diff_info["diff"]

    restored = restore_checkpoint(tmp_path, cp.checkpoint_id)
    assert restored["restored_checkpoint_id"] == cp.checkpoint_id
    assert restored["safety_checkpoint_id"]
    assert target.read_text(encoding="utf-8") == "x = 2\n"


def test_hybrid_memory_search_export_import_and_mcp_wiring(tmp_path: Path) -> None:
    store = MemoryStore(db_path=tmp_path / "mem.db")
    store.upsert_memory(
        content="أحمد بيفضل استخدام قاعدة بيانات SQLite WAL للمشاريع المحلية",
        kind="global",
        category="preference",
    )
    # Query with normalized Arabic variant ('احمد' instead of 'أحمد') + partial match
    hits = store.hybrid_search_memories(query="احمد قاعدة بيانات محليه", limit=5)
    assert len(hits) >= 1
    assert "SQLite WAL" in hits[0].content

    exported = store.export_memories()
    assert len(exported) == 1

    store2 = MemoryStore(db_path=tmp_path / "mem2.db")
    res = store2.import_memories(exported)
    assert res["imported"] == 1
    assert store2.stats()["total"] == 1

    # Verify auto-wiring registers both dipo-memory and dipo-codebase + new slash commands
    claude_json = ensure_claude_mcp_memory_wired(
        proxy_root_url="http://127.0.0.1:8082",
        auth_token="tok_test",
        home=tmp_path,
    )
    cfg = json.loads(claude_json.read_text(encoding="utf-8"))
    assert DIPO_MCP_SERVER_NAME in cfg["mcpServers"]
    assert DIPO_CODEBASE_MCP_SERVER_NAME in cfg["mcpServers"]
    assert cfg["mcpServers"][DIPO_CODEBASE_MCP_SERVER_NAME]["url"].endswith("/mcp/codebase")

    cmds = ensure_claude_slash_commands(home=tmp_path)
    cmd_names = {p.name for p in cmds}
    assert {"remember.md", "memories.md", "forget.md", "map.md", "checkpoint.md", "undo.md"} <= cmd_names
