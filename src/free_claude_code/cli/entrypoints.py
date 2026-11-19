"""Lightweight entry points for installed Dipo Code commands."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from free_claude_code.core.version import package_version

from .banner import format_dipo_banner, print_dipo_banner


def serve(argv: Sequence[str] | None = None) -> None:
    """Start the FastAPI server (registered as ``dipo-code`` / ``fcc-server``)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--help" in args or "-h" in args:
        print(
            format_dipo_banner(
                subtitle="High-Performance AI Coding Proxy & Persistent Memory Engine",
                command_hint="Usage: dipo-code [--version] [--help] [--auto-started]",
            )
        )
        print(
            "\nStarts the local Dipo Code proxy server and opens the Admin Dashboard."
        )
        return
    if _print_version_if_requested(args):
        return

    console_logging = "--auto-started" not in args
    if console_logging:
        print_dipo_banner(
            subtitle="Local AI Gateway · Persistent Memory · Prompt Caching",
        )

    # Keep the server composition root off metadata-only command paths.
    from free_claude_code.cli.commands import serve as run_server

    run_server(console_logging=console_logging)


def _print_version_if_requested(argv: Sequence[str] | None) -> bool:
    args = sys.argv[1:] if argv is None else argv
    if "--version" not in args:
        return False
    print(f"dipo-claude-code {package_version()}")
    return True


def doctor(argv: Sequence[str] | None = None) -> None:
    """Print and copy a local diagnostic report (registered as ``dipo-doctor`` / ``fcc-doctor``)."""
    if _print_version_if_requested(argv):
        return
    from free_claude_code.cli.doctor import main

    main(argv)
