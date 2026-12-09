"""Model pricing catalog and cache-savings estimator for Dipo Code telemetry."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """USD per 1,000,000 tokens."""

    input_per_m: float
    output_per_m: float
    cache_read_per_m: float
    cache_write_per_m: float


_LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio", "llamacpp"})

# Ordered substring match table (most specific first).
_PRICING_RULES: tuple[tuple[str, ModelPricing], ...] = (
    # Anthropic Claude family
    ("claude-opus-4", ModelPricing(15.0, 75.0, 1.5, 18.75)),
    ("claude-3-opus", ModelPricing(15.0, 75.0, 1.5, 18.75)),
    ("claude-sonnet-4", ModelPricing(3.0, 15.0, 0.3, 3.75)),
    ("claude-3-7-sonnet", ModelPricing(3.0, 15.0, 0.3, 3.75)),
    ("claude-3-5-sonnet", ModelPricing(3.0, 15.0, 0.3, 3.75)),
    ("claude-haiku-4", ModelPricing(0.8, 4.0, 0.08, 1.0)),
    ("claude-3-5-haiku", ModelPricing(0.8, 4.0, 0.08, 1.0)),
    ("claude-3-haiku", ModelPricing(0.25, 1.25, 0.03, 0.3)),
    # OpenAI family
    ("gpt-5", ModelPricing(2.5, 10.0, 0.25, 2.5)),
    ("gpt-4.1-mini", ModelPricing(0.4, 1.6, 0.1, 0.4)),
    ("gpt-4.1-nano", ModelPricing(0.1, 0.4, 0.025, 0.1)),
    ("gpt-4.1", ModelPricing(2.0, 8.0, 0.5, 2.0)),
    ("gpt-4o-mini", ModelPricing(0.15, 0.6, 0.075, 0.15)),
    ("gpt-4o", ModelPricing(2.5, 10.0, 1.25, 2.5)),
    ("o3-mini", ModelPricing(1.1, 4.4, 0.55, 1.1)),
    ("o4-mini", ModelPricing(1.1, 4.4, 0.275, 1.1)),
    ("o3", ModelPricing(10.0, 40.0, 2.5, 10.0)),
    ("o1", ModelPricing(15.0, 60.0, 7.5, 15.0)),
    # Google Gemini family
    ("gemini-2.5-pro", ModelPricing(1.25, 10.0, 0.31, 1.25)),
    ("gemini-2.5-flash", ModelPricing(0.15, 0.6, 0.0375, 0.15)),
    ("gemini-2.0-flash", ModelPricing(0.1, 0.4, 0.025, 0.1)),
    ("gemini-3", ModelPricing(1.25, 10.0, 0.31, 1.25)),
    # DeepSeek family
    ("deepseek-reasoner", ModelPricing(0.55, 2.19, 0.14, 0.55)),
    ("deepseek-r1", ModelPricing(0.55, 2.19, 0.14, 0.55)),
    ("deepseek-chat", ModelPricing(0.27, 1.10, 0.07, 0.27)),
    ("deepseek-v3", ModelPricing(0.27, 1.10, 0.07, 0.27)),
    # Qwen family
    ("qwen3-coder", ModelPricing(0.3, 1.2, 0.06, 0.3)),
    ("qwen-2.5-coder", ModelPricing(0.2, 0.8, 0.04, 0.2)),
    ("qwen", ModelPricing(0.25, 1.0, 0.05, 0.25)),
    # xAI Grok
    ("grok-3-mini", ModelPricing(0.3, 0.5, 0.075, 0.3)),
    ("grok-3", ModelPricing(3.0, 15.0, 0.75, 3.0)),
    ("grok-code", ModelPricing(0.5, 2.0, 0.125, 0.5)),
    # Mistral / Codestral
    ("codestral", ModelPricing(0.3, 0.9, 0.1, 0.3)),
    ("mistral-large", ModelPricing(2.0, 6.0, 0.5, 2.0)),
    # Llama / Groq / NIM open-weight defaults
    ("llama-3.3", ModelPricing(0.59, 0.79, 0.15, 0.59)),
    ("llama-4", ModelPricing(0.4, 1.2, 0.1, 0.4)),
    ("nemotron", ModelPricing(0.0, 0.0, 0.0, 0.0)),
    ("kimi", ModelPricing(0.6, 2.5, 0.15, 0.6)),
    ("minimax", ModelPricing(0.4, 1.6, 0.1, 0.4)),
    ("glm-", ModelPricing(0.5, 2.0, 0.125, 0.5)),
)

_DEFAULT_CLOUD_PRICING = ModelPricing(0.5, 1.5, 0.1, 0.5)
_ZERO_PRICING = ModelPricing(0.0, 0.0, 0.0, 0.0)


def lookup_model_pricing(
    provider_id: str | None, model: str | None
) -> ModelPricing:
    """Resolve estimated per-million-token pricing for a provider/model pair."""
    prov = (provider_id or "").strip().lower()
    if prov in _LOCAL_PROVIDERS:
        return _ZERO_PRICING
    mod = (model or "").strip().lower()
    if mod.endswith(":free"):
        return _ZERO_PRICING
    for needle, pricing in _PRICING_RULES:
        if needle in mod:
            return pricing
    if prov == "nvidia_nim":
        return _ZERO_PRICING
    return _DEFAULT_CLOUD_PRICING


def estimate_request_cost(
    *,
    provider_id: str | None,
    model: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> tuple[float, float]:
    """Return ``(estimated_cost_usd, cache_savings_usd)`` for one request."""
    pricing = lookup_model_pricing(provider_id, model)
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    read_tok = max(0, int(cache_read_tokens))
    write_tok = max(0, int(cache_creation_tokens))

    cost = (
        (in_tok * pricing.input_per_m)
        + (out_tok * pricing.output_per_m)
        + (read_tok * pricing.cache_read_per_m)
        + (write_tok * pricing.cache_write_per_m)
    ) / 1_000_000.0

    # Savings from reading cached tokens instead of paying full input rate.
    saved = max(
        0.0,
        (read_tok * max(0.0, pricing.input_per_m - pricing.cache_read_per_m))
        / 1_000_000.0,
    )
    return round(cost, 8), round(saved, 8)
