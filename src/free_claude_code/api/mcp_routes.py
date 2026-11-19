"""Built-in Streamable HTTP JSON-RPC 2.0 MCP Memory Server (/mcp/memory)."""

from __future__ import annotations

import json
from typing import Any, cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from free_claude_code.core.version import package_version
from free_claude_code.memory import (
    VALID_MEMORY_KINDS,
    DuplicateMemoryError,
    MemoryKind,
    MemoryStore,
    SessionMemoryCache,
    get_default_memory_store,
    get_default_session_memory_cache,
)

from .dependencies import require_proxy_auth

router = APIRouter()

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_MEMORY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "memory_search",
        "description": (
            "Search Dipo Code's persistent cross-session memory (Unicode/Arabic + English FTS5). "
            "Returns matching global preferences, project decisions, and session summaries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional keyword or natural-language search query.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["global", "project", "session"],
                    "description": "Optional scope kind filter.",
                },
                "project_scope": {
                    "type": "string",
                    "description": "Optional project directory / repository root path.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 20,
                    "description": "Maximum number of memories to return.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_save",
        "description": (
            "Save a durable coding preference, architectural decision, or session summary into "
            "Dipo Code's persistent memory store (~/.fcc/memory.db)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["content"],
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The durable fact, rule, or decision to remember.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["global", "project", "session"],
                    "default": "project",
                    "description": "Memory scope: 'global', 'project', or 'session'.",
                },
                "project_scope": {
                    "type": "string",
                    "description": "Project path (ignored when kind='global').",
                },
                "category": {
                    "type": "string",
                    "default": "general",
                    "description": "Category tag such as 'preference', 'architecture', 'bugfix'.",
                },
                "tags": {
                    "type": "string",
                    "default": "",
                    "description": "Optional space-separated tags for search.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_update",
        "description": "Update an existing persistent memory entry by its ID.",
        "inputSchema": {
            "type": "object",
            "required": ["memory_id", "content"],
            "properties": {
                "memory_id": {
                    "type": "string",
                    "description": "Exact ID of the memory entry to update (e.g. mem_a1b2c3d4e5f6).",
                },
                "content": {
                    "type": "string",
                    "description": "Updated memory content.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["global", "project", "session"],
                    "default": "global",
                },
                "project_scope": {
                    "type": "string",
                    "default": "",
                },
                "category": {
                    "type": "string",
                    "default": "general",
                },
                "tags": {
                    "type": "string",
                    "default": "",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_forget",
        "description": (
            "Delete persistent memory entries by exact ID, escaped keyword within a scope, "
            "or clear all entries when clear_all=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {
                    "type": "string",
                    "description": "Exact memory ID to delete.",
                },
                "query": {
                    "type": "string",
                    "description": "Keyword substring to match for deletion.",
                },
                "project_scope": {
                    "type": "string",
                    "description": "Restrict keyword deletion to this project scope.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["global", "project", "session"],
                    "description": "Optional scope kind filter.",
                },
                "clear_all": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, clear matching memories (or all memories).",
                },
            },
            "additionalProperties": False,
        },
    },
]


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(
    req_id: Any, code: int, message: str, *, data: Any = None
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _tool_text_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, indent=2)
    )
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def dispatch_mcp_memory_request(
    payload: dict[str, Any],
    *,
    store: MemoryStore | None = None,
    session_cache: SessionMemoryCache | None = None,
) -> dict[str, Any]:
    """Execute one JSON-RPC 2.0 MCP memory request synchronously."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request")

    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id, -32600, "Missing JSON-RPC method")

    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "dipo-memory",
                    "version": package_version(),
                },
            },
        )

    if method in {"notifications/initialized", "ping"}:
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": MCP_MEMORY_TOOLS})

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(tool_name, str):
            return _jsonrpc_error(req_id, -32602, "Missing tool name in tools/call")
        args = arguments if isinstance(arguments, dict) else {}
        mem_store = store or get_default_memory_store()
        cache = session_cache or get_default_session_memory_cache()
        result = _execute_mcp_tool(tool_name, args, store=mem_store, cache=cache)
        if result is None:
            return _jsonrpc_error(req_id, -32602, f"Unknown MCP memory tool: {tool_name}")
        return _jsonrpc_result(req_id, result)

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def _execute_mcp_tool(
    tool_name: str,
    args: dict[str, Any],
    *,
    store: MemoryStore,
    cache: SessionMemoryCache,
) -> dict[str, Any] | None:
    if tool_name == "memory_search":
        query = args.get("query")
        kind = args.get("kind")
        project_scope = args.get("project_scope")
        raw_limit = args.get("limit", 20)
        limit = max(1, min(int(raw_limit), 100)) if isinstance(raw_limit, int) else 20
        records = store.list_memories(
            kind=str(kind) if isinstance(kind, str) and kind in VALID_MEMORY_KINDS else None,
            project_scope=str(project_scope) if isinstance(project_scope, str) else None,
            query=str(query) if isinstance(query, str) and query.strip() else None,
            limit=limit,
        )
        return _tool_text_result(
            {
                "count": len(records),
                "memories": [r.as_dict() for r in records],
                "stats": store.stats(),
            }
        )

    if tool_name == "memory_save":
        content = args.get("content")
        if not isinstance(content, str) or not content.strip():
            return _tool_text_result("Error: 'content' must be a non-empty string.", is_error=True)
        raw_kind = str(args.get("kind") or ("project" if args.get("project_scope") else "global"))
        if raw_kind not in VALID_MEMORY_KINDS:
            return _tool_text_result(f"Error: invalid kind {raw_kind!r}.", is_error=True)
        try:
            record = store.upsert_memory(
                content=content,
                kind=cast(MemoryKind, raw_kind),
                project_scope=str(args.get("project_scope") or ""),
                category=str(args.get("category") or "general"),
                tags=str(args.get("tags") or ""),
            )
        except (DuplicateMemoryError, ValueError) as exc:
            return _tool_text_result(f"Error: {exc}", is_error=True)
        cache.invalidate()
        return _tool_text_result({"saved": True, "memory": record.as_dict()})

    if tool_name == "memory_update":
        memory_id = args.get("memory_id")
        content = args.get("content")
        if not isinstance(memory_id, str) or not memory_id.strip():
            return _tool_text_result("Error: 'memory_id' is required.", is_error=True)
        if not isinstance(content, str) or not content.strip():
            return _tool_text_result("Error: 'content' must be a non-empty string.", is_error=True)
        existing = store.get_memory(memory_id.strip())
        if existing is None:
            return _tool_text_result(f"Error: memory '{memory_id}' not found.", is_error=True)
        raw_kind = str(args.get("kind") or existing.kind)
        if raw_kind not in VALID_MEMORY_KINDS:
            return _tool_text_result(f"Error: invalid kind {raw_kind!r}.", is_error=True)
        try:
            record = store.update_memory(
                memory_id.strip(),
                content=content,
                kind=cast(MemoryKind, raw_kind),
                project_scope=(
                    str(args["project_scope"])
                    if "project_scope" in args
                    else existing.project_scope
                ),
                category=str(args.get("category") or existing.category),
                tags=str(args["tags"]) if "tags" in args else existing.tags,
            )
        except (DuplicateMemoryError, ValueError) as exc:
            return _tool_text_result(f"Error: {exc}", is_error=True)
        cache.invalidate()
        return _tool_text_result(
            {"updated": record is not None, "memory": record.as_dict() if record else None}
        )

    if tool_name == "memory_forget":
        if bool(args.get("clear_all")):
            kind = args.get("kind")
            scope = args.get("project_scope")
            removed = store.clear_memories(
                kind=str(kind) if isinstance(kind, str) and kind in VALID_MEMORY_KINDS else None,
                project_scope=str(scope) if isinstance(scope, str) and scope.strip() else None,
            )
            cache.invalidate()
            return _tool_text_result({"deleted": removed, "stats": store.stats()})
        memory_id = args.get("memory_id")
        if isinstance(memory_id, str) and memory_id.strip():
            deleted = store.delete_memory(memory_id.strip())
            if deleted:
                cache.invalidate()
            return _tool_text_result({"deleted": int(deleted), "id": memory_id.strip()})
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return _tool_text_result(
                "Error: provide 'memory_id', 'query', or 'clear_all=true'.",
                is_error=True,
            )
        scope = args.get("project_scope")
        kind = args.get("kind")
        removed = store.delete_matching(
            query.strip(),
            project_scope=str(scope) if isinstance(scope, str) and scope.strip() else None,
            kind=str(kind) if isinstance(kind, str) and kind in VALID_MEMORY_KINDS else None,
        )
        if removed:
            cache.invalidate()
        return _tool_text_result({"deleted": removed, "query": query.strip()})

    return None


@router.post("/mcp/memory")
async def mcp_memory_endpoint(
    request: Request,
    _auth=Depends(require_proxy_auth),
) -> JSONResponse:
    """Handle JSON-RPC 2.0 MCP memory requests from Claude Code and MCP clients."""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_jsonrpc_error(None, -32700, "Parse error: invalid JSON payload"),
        )
    if isinstance(payload, list):
        responses = [dispatch_mcp_memory_request(item) for item in payload]
        return JSONResponse(content=responses, headers={"Cache-Control": "no-store"})
    response = dispatch_mcp_memory_request(payload)
    return JSONResponse(content=response, headers={"Cache-Control": "no-store"})
