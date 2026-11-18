"""Installed Claude launcher: native command handling with an FCC connection."""

from collections.abc import Sequence

from free_claude_code.harnesses.claude import CLAUDE_BINARY_NAME, build_claude_proxy_env
from free_claude_code.harnesses.launch import PreparedLaunch
from free_claude_code.harnesses.resources import LaunchResources

from .runner import HarnessSpec, LaunchContext, launch_harness


def _configure(
    ctx: LaunchContext, args: list[str], _files: LaunchResources
) -> PreparedLaunch:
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


def launch(argv: Sequence[str] | None = None) -> None:
    args = list(argv) if argv is not None else None
    check_args = args if args is not None else __import__("sys").argv[1:]
    if "--dipo-help" in check_args or (
        check_args == ["--help"]
        and not __import__("shutil").which(CLAUDE_BINARY_NAME)
    ):
        print(
            "Dipo Claude Launcher (dipo-claude) — by Mohamed Dipo\n"
            "\n"
            "Usage: dipo-claude [claude-code-args...]\n"
            "\n"
            "Automatically starts/connects to the local Dipo Code proxy (with Persistent\n"
            "Cross-Session Memory & Universal Prompt Caching) and launches Claude Code."
        )
        return
    launch_harness(SPEC, argv)
