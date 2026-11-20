"""Streaming parser for provider-emitted thinking tags."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum


class ContentType(Enum):
    """Type of content chunk."""

    TEXT = "text"
    THINKING = "thinking"


@dataclass
class ContentChunk:
    """A chunk of parsed content."""

    type: ContentType
    content: str


class ThinkTagParser:
    """Streaming code-fence-aware parser for ``<think>``, ``<thinking>``, and ``<thought>`` tags.

    Handles partial tags and Markdown code fences (`` ``` `` / `` ~~~ ``) across
    chunk boundaries, and supports disabling extraction for non-reasoning models.
    """

    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"
    _OPEN_RE = re.compile(r"<(think|thinking|thought)>", re.IGNORECASE)
    _CLOSE_RE = re.compile(r"</(think|thinking|thought)>", re.IGNORECASE)
    _FENCE_RE = re.compile(r"```+|~~~+")
    _ALL_TAGS = (
        "<think>",
        "<thinking>",
        "<thought>",
        "</think>",
        "</thinking>",
        "</thought>",
    )

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        self._buffer: str = ""
        self._in_think_tag: bool = False
        self._active_close_tag: str | None = None
        self._in_code_fence: str | None = None

    @property
    def enabled(self) -> bool:
        """Whether tag extraction is active for this stream."""
        return self._enabled

    @property
    def in_think_mode(self) -> bool:
        """Whether currently inside a think tag."""
        return self._in_think_tag

    def feed(self, content: str) -> Iterator[ContentChunk]:
        """Feed content and yield parsed chunks."""
        if not content:
            return
        if not self._enabled:
            yield ContentChunk(ContentType.TEXT, content)
            return

        self._buffer += content

        while self._buffer:
            prev_len = len(self._buffer)
            prev_in_think = self._in_think_tag
            prev_in_fence = self._in_code_fence
            if not self._in_think_tag:
                chunk = self._parse_outside_think()
            else:
                chunk = self._parse_inside_think()

            if chunk:
                yield chunk
            elif (
                len(self._buffer) == prev_len
                and self._in_think_tag == prev_in_think
                and self._in_code_fence == prev_in_fence
            ):
                break

    def _parse_outside_think(self) -> ContentChunk | None:
        """Parse content outside think tags while ignoring fenced code blocks."""
        if self._in_code_fence is not None:
            fence = self._in_code_fence
            fence_end_idx = self._buffer.find(fence)
            if fence_end_idx != -1:
                close_pos = fence_end_idx + len(fence)
                # Consume any extra fence characters if part of a longer run
                while (
                    close_pos < len(self._buffer) and self._buffer[close_pos] == fence[0]
                ):
                    close_pos += 1
                emit = self._buffer[:close_pos]
                self._buffer = self._buffer[close_pos:]
                self._in_code_fence = None
                return ContentChunk(ContentType.TEXT, emit) if emit else None

            fence_char = fence[0]
            tail_len = 0
            while (
                tail_len < len(self._buffer)
                and self._buffer[-1 - tail_len] == fence_char
            ):
                tail_len += 1
            if 0 < tail_len < len(fence):
                emit = self._buffer[:-tail_len]
                self._buffer = self._buffer[-tail_len:]
                return ContentChunk(ContentType.TEXT, emit) if emit else None

            emit = self._buffer
            self._buffer = ""
            return ContentChunk(ContentType.TEXT, emit) if emit else None

        fence_match = self._FENCE_RE.search(self._buffer)
        open_match = self._OPEN_RE.search(self._buffer)
        close_match = self._CLOSE_RE.search(self._buffer)

        candidates: list[tuple[int, str, re.Match[str]]] = []
        if fence_match is not None:
            candidates.append((fence_match.start(), "fence", fence_match))
        if open_match is not None:
            candidates.append((open_match.start(), "open", open_match))
        if close_match is not None:
            candidates.append((close_match.start(), "close", close_match))

        if candidates:
            _, kind, match = min(candidates, key=lambda item: item[0])
            if kind == "fence":
                emit = self._buffer[: match.end()]
                self._buffer = self._buffer[match.end() :]
                self._in_code_fence = match.group(0)
                return ContentChunk(ContentType.TEXT, emit) if emit else None
            if kind == "close":
                pre_orphan = self._buffer[: match.start()]
                self._buffer = self._buffer[match.end() :]
                return ContentChunk(ContentType.TEXT, pre_orphan) if pre_orphan else None
            pre_think = self._buffer[: match.start()]
            tag_name = match.group(1).lower()
            self._buffer = self._buffer[match.end() :]
            self._in_think_tag = True
            self._active_close_tag = f"</{tag_name}>"
            return ContentChunk(ContentType.TEXT, pre_think) if pre_think else None

        hold_idx: int | None = None
        last_bracket = self._buffer.rfind("<")
        if last_bracket != -1:
            potential_tag = self._buffer[last_bracket:].lower()
            if any(
                tag.startswith(potential_tag) and len(potential_tag) < len(tag)
                for tag in self._ALL_TAGS
            ):
                hold_idx = last_bracket

        if hold_idx is None:
            for fence_char in ("`", "~"):
                if self._buffer.endswith(fence_char):
                    tail_len = 0
                    while (
                        tail_len < len(self._buffer)
                        and self._buffer[-1 - tail_len] == fence_char
                    ):
                        tail_len += 1
                    if 0 < tail_len < 3:
                        hold_idx = len(self._buffer) - tail_len
                    break

        if hold_idx is not None:
            emit = self._buffer[:hold_idx]
            self._buffer = self._buffer[hold_idx:]
            return ContentChunk(ContentType.TEXT, emit) if emit else None

        emit = self._buffer
        self._buffer = ""
        return ContentChunk(ContentType.TEXT, emit) if emit else None

    def _parse_inside_think(self) -> ContentChunk | None:
        """Parse content inside think tags."""
        close_tag = self._active_close_tag or self.CLOSE_TAG
        think_end = self._buffer.lower().find(close_tag)

        if think_end == -1:
            last_bracket = self._buffer.rfind("<")
            if last_bracket != -1 and len(self._buffer) - last_bracket < len(close_tag):
                potential_tag = self._buffer[last_bracket:].lower()
                if close_tag.startswith(potential_tag):
                    emit = self._buffer[:last_bracket]
                    self._buffer = self._buffer[last_bracket:]
                    return ContentChunk(ContentType.THINKING, emit) if emit else None

            emit = self._buffer
            self._buffer = ""
            return ContentChunk(ContentType.THINKING, emit) if emit else None

        thinking_content = self._buffer[:think_end]
        self._buffer = self._buffer[think_end + len(close_tag) :]
        self._in_think_tag = False
        self._active_close_tag = None
        return ContentChunk(ContentType.THINKING, thinking_content) if thinking_content else None

    def flush(self) -> ContentChunk | None:
        """Flush any remaining buffered content."""
        if self._buffer:
            chunk_type = (
                ContentType.THINKING if self._in_think_tag else ContentType.TEXT
            )
            content = self._buffer
            self._buffer = ""
            return ContentChunk(chunk_type, content)
        return None
