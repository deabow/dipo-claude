"""Process-lifetime provider adaptation memory surviving config reloads."""

from collections.abc import Callable
from typing import TypeVar, cast

_T = TypeVar("_T")


class ProviderAdaptationCache:
    """Own adaptive provider lessons (output caps, text-only models, reasoning vocabularies).

    Lives at the runtime-manager / process lifetime rather than per provider instance
    so configuration reloads do not re-trigger cold rejections from upstream APIs.
    """

    def __init__(self) -> None:
        self._output_caps: dict[str, object] = {}
        self._text_only: dict[str, object] = {}
        self._reasoning_vocabularies: dict[str, dict[str, frozenset[str]]] = {}

    def output_caps(self, provider_name: str, factory: Callable[[], _T]) -> _T:
        """Return the persistent output-cap memory store for a provider."""
        memory = self._output_caps.get(provider_name)
        if memory is None:
            memory = factory()
            self._output_caps[provider_name] = memory
        return cast(_T, memory)

    def text_only(self, provider_name: str, factory: Callable[[], _T]) -> _T:
        """Return the persistent text-only models store for a provider."""
        memory = self._text_only.get(provider_name)
        if memory is None:
            memory = factory()
            self._text_only[provider_name] = memory
        return cast(_T, memory)

    def reasoning_vocabularies(self, provider_name: str) -> dict[str, frozenset[str]]:
        """Return the persistent per-model accepted reasoning effort mapping."""
        vocabularies = self._reasoning_vocabularies.get(provider_name)
        if vocabularies is None:
            vocabularies = {}
            self._reasoning_vocabularies[provider_name] = vocabularies
        return vocabularies
