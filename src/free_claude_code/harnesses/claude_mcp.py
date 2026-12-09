"""Auto-wire Dipo Code's MCP Memory server and native slash commands into Claude Code CLI."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from loguru import logger

DIPO_MCP_SERVER_NAME = "dipo-memory"
DIPO_CODEBASE_MCP_SERVER_NAME = "dipo-codebase"
DIPO_MANAGED_MARKER = "<!-- dipo-code-managed -->"

_MANAGED_SLASH_COMMANDS: dict[str, str] = {
    "remember.md": f"""{DIPO_MANAGED_MARKER}
---
description: Save a durable coding preference, convention, or architectural decision into Dipo Code persistent memory.
argument-hint: "[--global|--project] <fact or rule to remember>"
---

Use the `dipo-memory` MCP tool `memory_save` to store the following memory from the user:

User arguments: `$ARGUMENTS`

Guidelines:
- If the arguments start with `--global`, set `kind: "global"` and leave `project_scope` empty.
- Otherwise set `kind: "project"` and pass the current working directory as `project_scope`.
- Choose a concise `category` (e.g. `preference`, `architecture`, `workflow`, `bugfix`) and relevant `tags`.
- Confirm clearly to the user once saved, showing the memory ID and scope.
""",
    "memories.md": f"""{DIPO_MANAGED_MARKER}
---
description: List or search persistent cross-session memories stored in Dipo Code.
argument-hint: "[optional search query]"
---

Use the `dipo-memory` MCP tool `memory_search` to list or search stored memories.

User search query (may be empty to list recent memories): `$ARGUMENTS`

Guidelines:
- Pass `query: "$ARGUMENTS"` when non-empty, and pass the current working directory as `project_scope` if relevant.
- Present the returned memories cleanly grouped by `global`, `project`, and `session`, showing each entry's ID, category, and content.
""",
    "forget.md": f"""{DIPO_MANAGED_MARKER}
---
description: Delete persistent memories by ID, keyword, or --all from Dipo Code memory.
argument-hint: "<memory_id | keyword | --all>"
---

Use the `dipo-memory` MCP tool `memory_forget` to remove matching memories.

User arguments: `$ARGUMENTS`

Guidelines:
- If `$ARGUMENTS` is `--all`, call `memory_forget` with `clear_all: true`.
- If `$ARGUMENTS` starts with `mem_`, call `memory_forget` with `memory_id`.
- If `$ARGUMENTS` starts with `--global`, strip `--global` and pass `kind: "global"` with the remaining keyword as `query`.
- Otherwise pass the current working directory as `project_scope` and `$ARGUMENTS` as `query` so unrelated projects and global memories are never deleted accidentally.
- Report the exact count of deleted memories.
""",
    "map.md": f"""{DIPO_MANAGED_MARKER}
---
description: Generate a fast AST structural Repo Map of the current project via Dipo Codebase MCP.
argument-hint: "[optional subdirectory path]"
---

Use the `dipo-codebase` MCP tool `codebase_repo_map` on `$ARGUMENTS` (or the current working directory if empty) and present a concise overview of the repository architecture and key modules.
""",
    "checkpoint.md": f"""{DIPO_MANAGED_MARKER}
---
description: Create a non-invasive Git shadow checkpoint before making risky changes.
argument-hint: "[optional label]"
---

Use the `dipo-codebase` MCP tool `checkpoint_create` on the current working directory with `label: "$ARGUMENTS"` (default `"manual"`). Report the created checkpoint ID and changed files count.
""",
    "undo.md": f"""{DIPO_MANAGED_MARKER}
---
description: List or restore a Dipo Code Git shadow checkpoint safely.
argument-hint: "[checkpoint_id]"
---

If `$ARGUMENTS` is empty, call `checkpoint_list` on the current working directory and show the latest checkpoints with their IDs and labels.
If `$ARGUMENTS` is provided, call `checkpoint_restore` with `checkpoint_id: "$ARGUMENTS"` on the current working directory and confirm the rollback (including the automatic safety checkpoint ID).
""",
}


def _atomic_write_text(path: Path, text: str, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        if private and os.name != "nt":
            fd = os.open(temp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        else:
            with temp_path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(temp_path, path)
        if private and os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        temp_path.unlink(missing_ok=True)


def ensure_claude_mcp_memory_wired(
    *,
    proxy_root_url: str,
    auth_token: str,
    home: Path | None = None,
) -> Path:
    """Register/update the `dipo-memory` HTTP MCP server in ~/.claude.json, preserving user config."""
    user_home = home if home is not None else Path.home()
    claude_json = user_home / ".claude.json"

    data: dict[str, Any] = {}
    if claude_json.is_file():
        try:
            loaded = json.loads(claude_json.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError) as exc:
            logger.warning("Could not parse {}: {} (skipping MCP wire)", claude_json, exc)
            return claude_json

    mcp_servers = data.get("mcpServers")
    if not isinstance(mcp_servers, dict):
        mcp_servers = {}
        data["mcpServers"] = mcp_servers

    endpoint_url = f"{proxy_root_url.rstrip('/')}/mcp/memory"
    desired_entry: dict[str, Any] = {
        "type": "http",
        "url": endpoint_url,
        "headers": {"Authorization": f"Bearer {auth_token}"},
    }
    codebase_url = f"{proxy_root_url.rstrip('/')}/mcp/codebase"
    desired_codebase_entry: dict[str, Any] = {
        "type": "http",
        "url": codebase_url,
        "headers": {"Authorization": f"Bearer {auth_token}"},
    }
    changed = False
    if mcp_servers.get(DIPO_MCP_SERVER_NAME) != desired_entry:
        mcp_servers[DIPO_MCP_SERVER_NAME] = desired_entry
        changed = True
    if mcp_servers.get(DIPO_CODEBASE_MCP_SERVER_NAME) != desired_codebase_entry:
        mcp_servers[DIPO_CODEBASE_MCP_SERVER_NAME] = desired_codebase_entry
        changed = True
    if changed:
        _atomic_write_text(
            claude_json,
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            private=True,
        )
    return claude_json


def ensure_claude_slash_commands(*, home: Path | None = None) -> tuple[Path, ...]:
    """Provision Dipo-managed /remember, /memories, and /forget commands without overwriting user files."""
    user_home = home if home is not None else Path.home()
    commands_dir = user_home / ".claude" / "commands"
    commands_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for filename, content in _MANAGED_SLASH_COMMANDS.items():
        target = commands_dir / filename
        if target.is_file():
            try:
                existing = target.read_text(encoding="utf-8")
            except OSError:
                continue
            if DIPO_MANAGED_MARKER not in existing:
                # Respect custom user command file — never overwrite.
                continue
            if existing == content:
                continue
        _atomic_write_text(target, content, private=False)
        written.append(target)
    return tuple(written)


def wire_claude_code_dipo_integrations(
    *,
    proxy_root_url: str,
    auth_token: str,
    home: Path | None = None,
) -> None:
    """Best-effort auto-wiring of MCP memory server and native slash commands for Claude Code."""
    try:
        ensure_claude_mcp_memory_wired(
            proxy_root_url=proxy_root_url,
            auth_token=auth_token,
            home=home,
        )
    except Exception as exc:
        logger.debug("Skipping Claude MCP auto-wiring: {}", exc)
    try:
        ensure_claude_slash_commands(home=home)
    except Exception as exc:
        logger.debug("Skipping Claude slash command provisioning: {}", exc)
