"""Dipo Code v3.0: Auto Multi-Key Pool Rotation, Smart Complexity Router & Budget Guard."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Literal

from free_claude_code.config.provider_catalog import PROVIDER_CATALOG
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic import MessagesRequest
from free_claude_code.telemetry import get_default_telemetry_store

ComplexityTier = Literal["light", "standard", "heavy"]

_HEAVY_KEYWORDS_RE = re.compile(
    r"\b("
    r"architect(?:ure)?|refactor|redesign|migrat(?:e|ion)|race\s+condition|deadlock|"
    r"memory\s+leak|security\s+audit|vulnerabilit(?:y|ies)|traceback|stack\s*trace|"
    r"root\s+cause|concurrency|distributed|benchmark|optimi[sz](?:e|ation)|"
    r"implement\s+from\s+scratch|multi[- ]file|system\s+design"
    r")\b",
    re.IGNORECASE,
)

_LIGHT_KEYWORDS_RE = re.compile(
    r"\b("
    r"commit\s+message|summarize|summary|title\s+for|rename|typo|format|"
    r"translate|explain\s+this\s+line|what\s+does\s+this|list\s+files|git\s+status"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ComplexityAssessment:
    """Deterministic complexity classification for a coding request."""

    tier: ComplexityTier
    score: int
    reason: str


def provider_key_count(settings: Settings, provider_id: str) -> int:
    """Return how many API keys are configured for ``provider_id``."""
    definition = settings.custom_provider(provider_id)
    if definition is not None:
        return len(definition.api_keys)
    descriptor = PROVIDER_CATALOG.get(provider_id)
    if descriptor is not None and descriptor.credential_attr:
        keys = getattr(settings, descriptor.credential_attr, ())
        return len(keys) if keys else 0
    return 0


class KeyPoolRotator:
    """Thread-safe round-robin rotator for providers with multiple configured API keys."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cursors: dict[str, int] = {}

    def rotated_key_numbers(self, provider_id: str, key_count: int) -> tuple[int, ...]:
        """Return 1-based key numbers rotated for load balancing across all configured keys."""
        if key_count <= 1:
            return (1,)
        with self._lock:
            cursor = self._cursors.get(provider_id, 0) % key_count
            self._cursors[provider_id] = (cursor + 1) % key_count
        return tuple(((cursor + offset) % key_count) + 1 for offset in range(key_count))

    def reset(self) -> None:
        with self._lock:
            self._cursors.clear()


_DEFAULT_KEY_ROTATOR = KeyPoolRotator()


def get_default_key_rotator() -> KeyPoolRotator:
    return _DEFAULT_KEY_ROTATOR


def _extract_last_user_text(request: MessagesRequest) -> str:
    for msg in reversed(request.messages):
        if msg.role != "user":
            continue
        content = msg.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text" and isinstance(
                        block.get("text"), str
                    ):
                        parts.append(block["text"])
                else:
                    block_type = getattr(block, "type", None)
                    text = getattr(block, "text", None)
                    if block_type == "text" and isinstance(text, str):
                        parts.append(text)
            if parts:
                return "\n".join(parts)
    return ""


def assess_messages_complexity(request: MessagesRequest) -> ComplexityAssessment:
    """Classify an Anthropic MessagesRequest into light / standard / heavy in <1ms."""
    score = 0
    reasons: list[str] = []

    thinking = getattr(request, "thinking", None)
    if thinking is not None:
        t_type = (
            thinking.get("type")
            if isinstance(thinking, dict)
            else getattr(thinking, "type", None)
        )
        if t_type in {"enabled", "adaptive"}:
            score += 3
            reasons.append("thinking_enabled")

    last_user = _extract_last_user_text(request)
    msg_count = len(request.messages)
    last_len = len(last_user)

    if _HEAVY_KEYWORDS_RE.search(last_user):
        score += 3
        reasons.append("heavy_intent")
    if "```" in last_user and last_len > 600:
        score += 2
        reasons.append("code_block")
    if msg_count >= 12:
        score += 2
        reasons.append("deep_conversation")
    elif msg_count <= 2 and last_len < 320 and not reasons:
        if _LIGHT_KEYWORDS_RE.search(last_user) or last_len < 120:
            score -= 2
            reasons.append("short_light_turn")

    if score >= 3:
        return ComplexityAssessment(
            tier="heavy", score=score, reason=",".join(reasons) or "high_complexity"
        )
    if score <= -1:
        return ComplexityAssessment(
            tier="light", score=score, reason=",".join(reasons) or "light_turn"
        )
    return ComplexityAssessment(
        tier="standard", score=score, reason=",".join(reasons) or "standard_turn"
    )


def select_smart_model_override(
    settings: Settings,
    request: MessagesRequest,
) -> tuple[str | None, str, str]:
    """Return ``(override_model_ref, tier, reason)`` from Budget Guard or Smart Router."""
    # 1. Budget Guard takes precedence if spend exceeded and fallback configured.
    if settings.budget_fallback_model and (
        settings.daily_budget_usd is not None or settings.monthly_budget_usd is not None
    ):
        try:
            budget = get_default_telemetry_store().check_budget(
                daily_budget_usd=settings.daily_budget_usd,
                monthly_budget_usd=settings.monthly_budget_usd,
            )
            if budget["exceeded"]:
                return (
                    settings.budget_fallback_model,
                    "budget",
                    "budget_guard_exceeded",
                )
        except Exception:
            pass

    # 2. Smart Complexity Router (opt-in via SMART_ROUTING_ENABLED=true).
    if not settings.smart_routing_enabled:
        return None, "", ""

    assessment = assess_messages_complexity(request)
    if assessment.tier == "light" and settings.smart_fast_model:
        return settings.smart_fast_model, "light", f"smart:{assessment.reason}"
    if assessment.tier == "heavy" and settings.smart_reasoning_model:
        return settings.smart_reasoning_model, "heavy", f"smart:{assessment.reason}"
    return None, assessment.tier, f"smart:{assessment.reason}"
