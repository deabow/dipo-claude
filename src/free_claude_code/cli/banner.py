"""Styled CLI terminal banners for Dipo Code with automatic NO_COLOR & ASCII fallback."""

from __future__ import annotations

import os
import sys
from typing import TextIO

from free_claude_code.core.version import package_version

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_CYAN = "\033[96m"
_EMERALD = "\033[92m"
_SLATE = "\033[90m"
_WHITE = "\033[97m"


def _supports_color(stream: TextIO) -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _supports_unicode(stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None) or sys.getdefaultencoding() or ""
    try:
        "╭─╮│╰╯⚡◆".encode(encoding)
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def format_dipo_banner(
    *,
    subtitle: str = "AI Coding Proxy · Persistent Memory · Universal Prompt Caching",
    command_hint: str | None = None,
    stream: TextIO | None = None,
    force_plain: bool = False,
) -> str:
    """Return a sleek boxed CLI banner for Dipo Code with NO_COLOR/ASCII fallback."""
    target = stream if stream is not None else sys.stdout
    use_color = (not force_plain) and _supports_color(target)
    use_unicode = (not force_plain) and _supports_unicode(target)
    version = package_version()

    title_plain = f"Dipo Code v{version} — by Mohamed Dipo"
    inner_width = max(len(title_plain) + 4, len(subtitle) + 4, 58)
    if command_hint:
        inner_width = max(inner_width, len(command_hint) + 4)

    if use_unicode:
        tl, tr, bl, br, hz, vt, mark = "╭", "╮", "╰", "╯", "─", "│", "◆"
    else:
        tl, tr, bl, br, hz, vt, mark = "+", "+", "+", "+", "-", "|", "*"

    def _c(code: str, text: str) -> str:
        return f"{code}{text}{_RESET}" if use_color else text

    border_line = hz * inner_width
    top = _c(_CYAN, f"{tl}{border_line}{tr}")
    bottom = _c(_CYAN, f"{bl}{border_line}{br}")

    title_pad = " " * max(0, inner_width - len(title_plain) - 4)
    title_styled = (
        f"{_c(_CYAN, vt)} "
        f"{_c(_EMERALD + _BOLD, mark)} "
        f"{_c(_WHITE + _BOLD, 'Dipo Code')} "
        f"{_c(_CYAN + _BOLD, f'v{version}')} "
        f"{_c(_DIM, '— by Mohamed Dipo')}"
        f"{title_pad} {_c(_CYAN, vt)}"
    )

    sub_text = subtitle if use_unicode else subtitle.replace("·", "|")
    sub_pad = " " * max(0, inner_width - len(sub_text) - 2)
    sub_styled = (
        f"{_c(_CYAN, vt)} {_c(_SLATE if use_color else '', sub_text)}{sub_pad} {_c(_CYAN, vt)}"
    )

    lines = [top, title_styled, sub_styled]
    if command_hint:
        hint_text = command_hint if use_unicode else command_hint.replace("·", "|")
        hint_pad = " " * max(0, inner_width - len(hint_text) - 2)
        lines.append(
            f"{_c(_CYAN, vt)} {_c(_EMERALD, hint_text)}{hint_pad} {_c(_CYAN, vt)}"
        )
    lines.append(bottom)
    return "\n".join(lines)


def print_dipo_banner(
    *,
    subtitle: str = "AI Coding Proxy · Persistent Memory · Universal Prompt Caching",
    command_hint: str | None = None,
    stream: TextIO | None = None,
) -> None:
    """Print the Dipo Code banner to the target stream."""
    target = stream if stream is not None else sys.stdout
    print(
        format_dipo_banner(
            subtitle=subtitle,
            command_hint=command_hint,
            stream=target,
        ),
        file=target,
    )
