"""Installed Claude launcher: native command handling with full Dipo Code integration."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence

from free_claude_code.cli.banner import format_dipo_banner
from free_claude_code.config.loader import get_settings
from free_claude_code.config.server_urls import local_proxy_root_url
from free_claude_code.harnesses.claude import CLAUDE_BINARY_NAME, build_claude_proxy_env
from free_claude_code.harnesses.claude_mcp import wire_claude_code_dipo_integrations
from free_claude_code.harnesses.launch import PreparedLaunch
from free_claude_code.harnesses.resources import LaunchResources

from .runner import HarnessSpec, LaunchContext, launch_harness


def _configure(
    ctx: LaunchContext, args: list[str], _files: LaunchResources
) -> PreparedLaunch:
    wire_claude_code_dipo_integrations(
        proxy_root_url=ctx.proxy_root_url,
        auth_token=ctx.auth_token,
    )
    return PreparedLaunch(
        [ctx.binary_path, *args],
        build_claude_proxy_env(
            proxy_root_url=ctx.proxy_root_url,
            auth_token=ctx.auth_token,
            base_env=ctx.base_env,
        ),
    )


SPEC = HarnessSpec(
    binary_name=CLAUDE_BINARY_NAME,
    display_name="Claude Code",
    install_hint="Install Claude Code with: npm install -g @anthropic-ai/claude-code",
    configure=_configure,
)


def update_claude_cli() -> int:
    """Update official Claude Code CLI and re-verify Dipo Code MCP & slash-command wiring."""
    print(
        format_dipo_banner(
            subtitle="Claude Code CLI Self-Updater & Dipo Integration Verifier",
            command_hint="Updating @anthropic-ai/claude-code to latest...",
        )
    )
    claude_bin = shutil.which(CLAUDE_BINARY_NAME)
    npm_bin = shutil.which("npm")
    if claude_bin:
        cmd = [claude_bin, "update"]
    elif npm_bin:
        cmd = [npm_bin, "install", "-g", "@anthropic-ai/claude-code@latest"]
    else:
        print(
            "Error: neither 'claude' nor 'npm' was found on PATH. "
            "Install Node.js / npm or Claude Code first.",
            file=sys.stderr,
        )
        return 1

    result = subprocess.run(cmd, check=False)
    if result.returncode != 0 and claude_bin and npm_bin:
        print(
            "`claude update` returned non-zero; falling back to `npm install -g @anthropic-ai/claude-code@latest`..."
        )
        result = subprocess.run(
            [npm_bin, "install", "-g", "@anthropic-ai/claude-code@latest"],
            check=False,
        )

    settings = get_settings()
    proxy_url = local_proxy_root_url(settings)
    wire_claude_code_dipo_integrations(
        proxy_root_url=proxy_url,
        auth_token=settings.proxy_auth_token,
    )
    print(
        f"Verified Dipo Code MCP memory ({proxy_url}/mcp/memory) and "
        "~/.claude/commands/{remember,memories,forget}.md."
    )
    return int(result.returncode)


def launch(argv: Sequence[str] | None = None) -> None:
    args = list(argv) if argv is not None else None
    check_args = args if args is not None else sys.argv[1:]
    if "--update-cli" in check_args:
        raise SystemExit(update_claude_cli())
    if "--dipo-help" in check_args or (
        check_args == ["--help"]
        and not shutil.which(CLAUDE_BINARY_NAME)
    ):
        print(
            format_dipo_banner(
                subtitle="Claude Code Launcher · Persistent Memory · MCP · Prompt Caching",
                command_hint="Usage: dipo-claude [--update-cli] [claude-code-args...]",
            )
        )
        print(
            "\nAutomatically wires Dipo Code's MCP memory server (~/.claude.json),\n"
            "provisions /remember, /memories, /forget commands (~/.claude/commands/),\n"
            "starts/connects to the local Dipo Code proxy, and launches Claude Code."
        )
        return
    launch_harness(SPEC, argv)
