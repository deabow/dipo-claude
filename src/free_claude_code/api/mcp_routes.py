"""Built-in Streamable HTTP JSON-RPC 2.0 MCP Memory Server (/mcp/memory)."""

from __future__ import annotations

import json
from typing import Any, cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from free_claude_code.checkpoints import (
    CheckpointError,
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
        clean_query = str(query).strip() if isinstance(query, str) and query.strip() else None
        clean_kind = str(kind) if isinstance(kind, str) and kind in VALID_MEMORY_KINDS else None
        clean_scope = str(project_scope) if isinstance(project_scope, str) else None
        if clean_query:
            records = store.hybrid_search_memories(
                query=clean_query,
                kind=clean_kind,
                project_scope=clean_scope,
                limit=limit,
            )
        else:
            records = store.list_memories(
                kind=clean_kind,
                project_scope=clean_scope,
                query=None,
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


MCP_CODEBASE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "codebase_repo_map",
        "description": (
            "Build a compact AST structural Repo Map (files, classes, functions, methods & line numbers) "
            "for a project directory in a single call."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "description": "Project root directory path."},
                "max_files": {"type": "integer", "default": 60, "minimum": 1, "maximum": 200},
                "max_depth": {"type": "integer", "default": 5, "minimum": 1, "maximum": 12},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codebase_find_symbol",
        "description": "Find class, function, method, or interface definitions across the codebase.",
        "inputSchema": {
            "type": "object",
            "required": ["query", "path"],
            "properties": {
                "query": {"type": "string", "description": "Symbol name or substring."},
                "path": {"type": "string", "description": "Project root directory path."},
                "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codebase_search",
        "description": "Fast regex/text code search across source files, skipping .git/node_modules/.venv.",
        "inputSchema": {
            "type": "object",
            "required": ["pattern", "path"],
            "properties": {
                "pattern": {"type": "string", "description": "Regex or literal text pattern."},
                "path": {"type": "string", "description": "Project root directory path."},
                "file_glob": {"type": "string", "description": "Optional filename glob (e.g. '*.py')."},
                "limit": {"type": "integer", "default": 40, "minimum": 1, "maximum": 150},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codebase_file_outline",
        "description": "Get an AST symbol outline (classes, functions, methods & line ranges) for one file.",
        "inputSchema": {
            "type": "object",
            "required": ["file_path"],
            "properties": {
                "file_path": {"type": "string", "description": "Path to the source file."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "checkpoint_create",
        "description": "Create a non-invasive Git shadow checkpoint before risky edits (does not pollute commit history).",
        "inputSchema": {
            "type": "object",
            "required": ["repo_path"],
            "properties": {
                "repo_path": {"type": "string", "description": "Path inside the Git repository."},
                "label": {"type": "string", "default": "agent", "description": "Short label for this checkpoint."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "checkpoint_list",
        "description": "List recent Dipo Code Git shadow checkpoints for a repository.",
        "inputSchema": {
            "type": "object",
            "required": ["repo_path"],
            "properties": {
                "repo_path": {"type": "string", "description": "Path inside the Git repository."},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "checkpoint_diff",
        "description": "Show the unified git diff between a shadow checkpoint and the current working tree.",
        "inputSchema": {
            "type": "object",
            "required": ["repo_path", "checkpoint_id"],
            "properties": {
                "repo_path": {"type": "string", "description": "Path inside the Git repository."},
                "checkpoint_id": {"type": "string", "description": "Checkpoint ID (e.g. cp-...)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "checkpoint_restore",
        "description": "Rollback tracked files to a Git shadow checkpoint (automatically takes a safety checkpoint first).",
        "inputSchema": {
            "type": "object",
            "required": ["repo_path", "checkpoint_id"],
            "properties": {
                "repo_path": {"type": "string", "description": "Path inside the Git repository."},
                "checkpoint_id": {"type": "string", "description": "Checkpoint ID to restore."},
            },
            "additionalProperties": False,
        },
    },
]


def _execute_codebase_tool(tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    if tool_name == "codebase_repo_map":
        path = str(args.get("path") or "").strip()
        if not path:
            return _tool_text_result("Error: 'path' is required.", is_error=True)
        return _tool_text_result(
            build_repo_map(
                path,
                max_files=int(args.get("max_files") or 60),
                max_depth=int(args.get("max_depth") or 5),
            )
        )
    if tool_name == "codebase_find_symbol":
        query = str(args.get("query") or "").strip()
        path = str(args.get("path") or "").strip()
        if not query or not path:
            return _tool_text_result("Error: 'query' and 'path' are required.", is_error=True)
        matches = find_symbol(query, path, limit=int(args.get("limit") or 30))
        return _tool_text_result({"count": len(matches), "matches": matches})
    if tool_name == "codebase_search":
        pattern = str(args.get("pattern") or "").strip()
        path = str(args.get("path") or "").strip()
        if not pattern or not path:
            return _tool_text_result("Error: 'pattern' and 'path' are required.", is_error=True)
        glob = args.get("file_glob")
        matches = search_code(
            pattern,
            path,
            file_glob=str(glob) if isinstance(glob, str) and glob.strip() else None,
            limit=int(args.get("limit") or 40),
        )
        return _tool_text_result({"count": len(matches), "matches": matches})
    if tool_name == "codebase_file_outline":
        file_path = str(args.get("file_path") or "").strip()
        if not file_path:
            return _tool_text_result("Error: 'file_path' is required.", is_error=True)
        return _tool_text_result(file_outline(file_path))

    try:
        if tool_name == "checkpoint_create":
            repo_path = str(args.get("repo_path") or "").strip()
            label = str(args.get("label") or "agent").strip()
            cp = create_checkpoint(repo_path, label=label)
            return _tool_text_result(cp.to_dict())
        if tool_name == "checkpoint_list":
            repo_path = str(args.get("repo_path") or "").strip()
            items = list_checkpoints(repo_path, limit=int(args.get("limit") or 20))
            return _tool_text_result({"count": len(items), "checkpoints": items})
        if tool_name == "checkpoint_diff":
            repo_path = str(args.get("repo_path") or "").strip()
            cp_id = str(args.get("checkpoint_id") or "").strip()
            return _tool_text_result(diff_checkpoint(repo_path, cp_id))
        if tool_name == "checkpoint_restore":
            repo_path = str(args.get("repo_path") or "").strip()
            cp_id = str(args.get("checkpoint_id") or "").strip()
            return _tool_text_result(restore_checkpoint(repo_path, cp_id))
    except CheckpointError as exc:
        return _tool_text_result(f"Checkpoint error: {exc}", is_error=True)

    return None


def dispatch_mcp_codebase_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Process one JSON-RPC 2.0 MCP request for the Codebase & Checkpoints server."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object")
    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if not isinstance(method, str):
        return _jsonrpc_error(req_id, -32600, "Invalid Request: missing method")

    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "dipo-codebase",
                    "version": package_version(),
                },
            },
        )
    if method in ("notifications/initialized", "ping"):
        return _jsonrpc_result(req_id, {})
    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": MCP_CODEBASE_TOOLS})
    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(tool_name, str):
            return _jsonrpc_error(req_id, -32602, "Invalid params: missing tool name")
        args_dict = arguments if isinstance(arguments, dict) else {}
        result = _execute_codebase_tool(tool_name, args_dict)
        if result is None:
            return _jsonrpc_error(req_id, -32601, f"Unknown tool: {tool_name}")
        return _jsonrpc_result(req_id, result)

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


@router.post("/mcp/codebase")
async def mcp_codebase_endpoint(
    request: Request,
    _auth=Depends(require_proxy_auth),
) -> JSONResponse:
    """Handle JSON-RPC 2.0 MCP Codebase Intelligence & Git Checkpoints requests."""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_jsonrpc_error(None, -32700, "Parse error: invalid JSON payload"),
        )
    if isinstance(payload, list):
        responses = [dispatch_mcp_codebase_request(item) for item in payload]
        return JSONResponse(content=responses, headers={"Cache-Control": "no-store"})
    response = dispatch_mcp_codebase_request(payload)
    return JSONResponse(content=response, headers={"Cache-Control": "no-store"})
