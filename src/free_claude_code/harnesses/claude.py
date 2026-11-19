"""Shared Claude Code environment policy & dynamic context scaling for Dipo Code."""

from __future__ import annotations

from collections.abc import Mapping

from free_claude_code.harnesses.environment import client_environment

CLAUDE_CODE_MAX_AUTO_COMPACT_WINDOW = 190_000
CLAUDE_CODE_MIN_AUTO_COMPACT_WINDOW = 8_192
CLAUDE_CODE_AUTO_COMPACT_WINDOW = str(CLAUDE_CODE_MAX_AUTO_COMPACT_WINDOW)
CLAUDE_BINARY_NAME = "claude"


def compute_auto_compact_window(model_context_window: int | None) -> int:
    """Compute CLAUDE_CODE_AUTO_COMPACT_WINDOW dynamically from the primary model context window."""
    if (
        model_context_window is None
        or isinstance(model_context_window, bool)
        or model_context_window <= 0
    ):
        return CLAUDE_CODE_MAX_AUTO_COMPACT_WINDOW
    scaled = int(min(model_context_window * 0.80, CLAUDE_CODE_MAX_AUTO_COMPACT_WINDOW))
    return max(min(CLAUDE_CODE_MIN_AUTO_COMPACT_WINDOW, model_context_window), scaled)


def scale_tokens_for_context_window(
    raw_tokens: int,
    *,
    model_context_window: int | None,
    reference_window: int = CLAUDE_CODE_MAX_AUTO_COMPACT_WINDOW,
) -> int:
    """Scale reported token counts proportionally for <190k models so Claude Code auto-compacts safely."""
    if raw_tokens <= 0:
        return max(0, raw_tokens)
    if (
        model_context_window is None
        or isinstance(model_context_window, bool)
        or model_context_window <= 0
        or model_context_window >= reference_window
    ):
        return raw_tokens
    return int(round(raw_tokens * (reference_window / model_context_window)))


def claude_proxy_values(
    proxy_root_url: str,
    auth_token: str,
    *,
    model_context_window: int | None = None,
) -> dict[str, str]:
    """Settings shared by launched Claude sessions and the VS Code extension."""
    compact_window = str(compute_auto_compact_window(model_context_window))
    return {
        "ANTHROPIC_BASE_URL": proxy_root_url,
        "ANTHROPIC_AUTH_TOKEN": auth_token,
        "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
        # Dipo Code uses Claude's separate classifier requests, not Anthropic server checks.
        "CLAUDE_CODE_AUTO_MODE_SERVER": "0",
        "CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": compact_window,
        # Keep Claude waiting while Dipo Code handles provider recovery.
        "CLAUDE_ENABLE_STREAM_WATCHDOG": "0",
        "CLAUDE_ENABLE_BYTE_WATCHDOG": "0",
        "API_FORCE_IDLE_TIMEOUT": "0",
        # Zero retains Claude's 5-minute non-streaming timeout. Use its timer cap.
        "API_TIMEOUT_MS": "2147483647",
        "DISABLE_FEEDBACK_COMMAND": "1",
        "DISABLE_ERROR_REPORTING": "1",
    }


def build_claude_proxy_env(
    *,
    proxy_root_url: str,
    auth_token: str,
    base_env: Mapping[str, str],
    model_context_window: int | None = None,
) -> dict[str, str]:
    """Return the canonical environment for Claude Code proxy sessions."""

    # Claude's aggregate traffic flag also suppresses gateway model discovery.
    return client_environment(
        base_env,
        proxy_root_url=proxy_root_url,
        remove_prefixes=("ANTHROPIC_",),
        remove_keys=("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",),
        updates=claude_proxy_values(
            proxy_root_url,
            auth_token,
            model_context_window=model_context_window,
        ),
    )
