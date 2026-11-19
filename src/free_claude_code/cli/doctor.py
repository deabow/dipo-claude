"""Print and copy a shareable local diagnostic report."""

import argparse
import json
import sys
from collections.abc import Sequence

from free_claude_code.runtime.diagnostics import collect_report

from .banner import format_dipo_banner, print_dipo_banner
from .clipboard import ClipboardUnavailable, copy_text


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="dipo-doctor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            format_dipo_banner(
                subtitle="Local Diagnostics & Integration Health Reporter",
                command_hint="Command: dipo-doctor [--disconnect-integrations]",
            )
            + "\n\nPrint and copy Dipo Code diagnostics for troubleshooting."
        ),
    )
    parser.add_argument(
        "--disconnect-integrations",
        action="store_true",
        help="Disconnect recognized Dipo Code editor/app integrations before uninstalling.",
    )
    args = parser.parse_args(argv)
    if args.disconnect_integrations:
        from free_claude_code.harnesses.integration_cleanup import (
            IntegrationCleanupError,
            disconnect_integrations,
        )

        try:
            disconnect_integrations()
        except IntegrationCleanupError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        print("Disconnected recognized Dipo Code editor/app integrations.")
        return
    print_dipo_banner(
        subtitle="Diagnostics Report — JSON emitted to stdout",
        stream=sys.stderr,
    )
    text = json.dumps(collect_report(), indent=2, ensure_ascii=False) + "\n"
    sys.stdout.write(text)
    try:
        copy_text(text)
    except ClipboardUnavailable:
        print("Clipboard unavailable. Copy the JSON above manually.", file=sys.stderr)
    else:
        print("Dipo Code diagnostics copied to the clipboard.", file=sys.stderr)
