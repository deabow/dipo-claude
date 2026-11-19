"""Run ordered model candidates as one response, falling back when one fails."""

from .health import (
    CandidateHealthRegistry,
    get_default_candidate_health_registry,
)
from .runner import stream_model_candidates
from .types import CandidateStreamOpener, WireApi

__all__ = [
    "CandidateHealthRegistry",
    "CandidateStreamOpener",
    "WireApi",
    "get_default_candidate_health_registry",
    "stream_model_candidates",
]
