"""Pydantic models for the Anthropic Messages protocol."""

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _AnthropicBlockBase(BaseModel):
    """Pass through protocol extensions such as ``cache_control``."""

    model_config = ConfigDict(extra="allow")


class ContentBlockText(_AnthropicBlockBase):
    type: Literal["text"]
    text: str


class ContentBlockImage(_AnthropicBlockBase):
    type: Literal["image"]
    source: dict[str, Any]


class ContentBlockDocument(_AnthropicBlockBase):
    """Anthropic document block (e.g. PDF files via the Files API)."""

    type: Literal["document"]
    source: dict[str, Any]


class ContentBlockToolUse(_AnthropicBlockBase):
    type: Literal["tool_use"]
    id: str
    name: str
    input: dict[str, Any]


class ContentBlockToolResult(_AnthropicBlockBase):
    type: Literal["tool_result"]
    tool_use_id: str
    content: str | list[Any] | dict[str, Any]


class ContentBlockThinking(_AnthropicBlockBase):
    type: Literal["thinking"]
    thinking: str
    signature: str | None = None


class ContentBlockRedactedThinking(_AnthropicBlockBase):
    type: Literal["redacted_thinking"]
    data: str


class ContentBlockServerToolUse(_AnthropicBlockBase):
    """Anthropic server-side tool invocation (e.g. ``web_search``, ``web_fetch``)."""

    type: Literal["server_tool_use"]
    id: str
    name: str
    input: dict[str, Any]


class ContentBlockWebSearchToolResult(_AnthropicBlockBase):
    type: Literal["web_search_tool_result"]
    tool_use_id: str
    content: Any


class ContentBlockWebFetchToolResult(_AnthropicBlockBase):
    type: Literal["web_fetch_tool_result"]
    tool_use_id: str
    content: Any


class SystemContent(_AnthropicBlockBase):
    type: Literal["text"]
    text: str


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: (
        str
        | list[
            ContentBlockText
            | ContentBlockImage
            | ContentBlockDocument
            | ContentBlockToolUse
            | ContentBlockToolResult
            | ContentBlockThinking
            | ContentBlockRedactedThinking
            | ContentBlockServerToolUse
            | ContentBlockWebSearchToolResult
            | ContentBlockWebFetchToolResult
        ]
    )
    reasoning_content: str | None = None


class Tool(_AnthropicBlockBase):
    name: str
    type: str | None = None
    description: str | None = None
    input_schema: dict[str, Any] | None = None


class ThinkingConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool | None = True
    type: str | None = None
    budget_tokens: int | None = None
    display: Literal["summarized", "omitted", "updates"] | None = None


def _extract_system_blocks_from_entry(entry: Any) -> list[dict[str, Any]]:
    """Convert a system string, SystemContent, or inline role=='system' message into system blocks."""
    if isinstance(entry, str):
        return [{"type": "text", "text": entry}] if entry else []
    if isinstance(entry, SystemContent):
        dumped = entry.model_dump(mode="python", exclude_none=True)
        return [dumped]
    if not isinstance(entry, Mapping):
        text = getattr(entry, "text", None)
        if isinstance(text, str):
            blk: dict[str, Any] = {"type": "text", "text": text}
            cc = getattr(entry, "cache_control", None)
            if isinstance(cc, Mapping):
                blk["cache_control"] = deepcopy(dict(cc))
            return [blk]
        return []

    # Direct system block dict: {"type": "text", "text": ...}
    if "role" not in entry and isinstance(entry.get("text"), str):
        blk = {"type": "text", "text": entry["text"]}
        if isinstance(entry.get("cache_control"), Mapping):
            blk["cache_control"] = deepcopy(dict(entry["cache_control"]))
        return [blk]

    # Inline message dict: {"role": "system", "content": ..., "cache_control": ...}
    msg_cc = (
        deepcopy(dict(entry["cache_control"]))
        if isinstance(entry.get("cache_control"), Mapping)
        else None
    )
    content = entry.get("content")
    blocks: list[dict[str, Any]] = []
    if isinstance(content, str):
        if content:
            blk = {"type": "text", "text": content}
            if msg_cc is not None:
                blk["cache_control"] = msg_cc
            blocks.append(blk)
        return blocks
    if isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                if part:
                    blocks.append({"type": "text", "text": part})
            elif isinstance(part, SystemContent):
                blocks.append(part.model_dump(mode="python", exclude_none=True))
            elif isinstance(part, Mapping):
                part_text = part.get("text")
                if isinstance(part_text, str):
                    blk = {"type": "text", "text": part_text}
                    if isinstance(part.get("cache_control"), Mapping):
                        blk["cache_control"] = deepcopy(dict(part["cache_control"]))
                    blocks.append(blk)
            elif hasattr(part, "text") and isinstance(getattr(part, "text"), str):
                blk = {"type": "text", "text": part.text}
                cc = getattr(part, "cache_control", None) or (
                    part.model_extra.get("cache_control")
                    if isinstance(getattr(part, "model_extra", None), dict)
                    else None
                )
                if isinstance(cc, Mapping):
                    blk["cache_control"] = deepcopy(dict(cc))
                blocks.append(blk)
        if msg_cc is not None and blocks and "cache_control" not in blocks[-1]:
            blocks[-1]["cache_control"] = msg_cc
    return blocks


def normalize_inline_system_messages(data: Any) -> Any:
    """Extract inline role=='system' items from ``messages`` and merge them into top-level ``system``."""
    if not isinstance(data, Mapping):
        return data
    messages = data.get("messages")
    if not isinstance(messages, list) or not any(
        (isinstance(m, Mapping) and m.get("role") == "system")
        or getattr(m, "role", None) == "system"
        for m in messages
    ):
        return data

    existing_system = data.get("system")
    system_blocks: list[dict[str, Any]] = []
    if isinstance(existing_system, str):
        if existing_system:
            system_blocks.append({"type": "text", "text": existing_system})
    elif isinstance(existing_system, list):
        for item in existing_system:
            system_blocks.extend(_extract_system_blocks_from_entry(item))

    filtered_messages: list[Any] = []
    for msg in messages:
        role = msg.get("role") if isinstance(msg, Mapping) else getattr(msg, "role", None)
        if role == "system":
            system_blocks.extend(_extract_system_blocks_from_entry(msg))
        else:
            filtered_messages.append(msg)

    updated = dict(data)
    updated["messages"] = filtered_messages
    if system_blocks:
        updated["system"] = system_blocks
    if isinstance(data, dict):
        data["messages"] = filtered_messages
        if system_blocks:
            data["system"] = system_blocks
        return data
    return updated


class MessagesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="before")
    @classmethod
    def _hoist_inline_system_messages(cls, value: Any) -> Any:
        return normalize_inline_system_messages(value)

    model: str
    original_model: str | None = Field(default=None, exclude=True)
    resolved_provider_model: str | None = Field(default=None, exclude=True)
    max_tokens: int | None = None
    messages: list[Message]
    system: str | list[SystemContent] | None = None
    stop_sequences: list[str] | None = None
    stream: bool = False
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    metadata: dict[str, Any] | None = None
    tools: list[Tool] | None = None
    tool_choice: dict[str, Any] | None = None
    thinking: ThinkingConfig | None = None
    cache_control: dict[str, Any] | None = None
    service_tier: str | None = None
    context_management: dict[str, Any] | None = None
    output_config: dict[str, Any] | None = None
    mcp_servers: list[dict[str, Any]] | None = None
    extra_body: dict[str, Any] | None = None
    betas: list[str] | None = Field(default=None, exclude=True)

    @field_validator("max_tokens", mode="before")
    @classmethod
    def _reject_boolean_output_limit(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("max_tokens must not be a boolean")
        return value


class TokenCountRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="before")
    @classmethod
    def _hoist_inline_system_messages(cls, value: Any) -> Any:
        return normalize_inline_system_messages(value)

    model: str
    original_model: str | None = Field(default=None, exclude=True)
    resolved_provider_model: str | None = Field(default=None, exclude=True)
    messages: list[Message]
    system: str | list[SystemContent] | None = None
    tools: list[Tool] | None = None
    thinking: ThinkingConfig | None = None
    cache_control: dict[str, Any] | None = None
    service_tier: str | None = None
    tool_choice: dict[str, Any] | None = None
    context_management: dict[str, Any] | None = None
    output_config: dict[str, Any] | None = None
    mcp_servers: list[dict[str, Any]] | None = None
    betas: list[str] | None = Field(default=None, exclude=True)


class TokenCountResponse(BaseModel):
    input_tokens: int


class NativeTokenCountMessage(BaseModel):
    """The outer message shape needed by local estimation, with opaque blocks."""

    model_config = ConfigDict(extra="allow", strict=True)

    role: str
    content: str | list[dict[str, Any]]


class NativeTokenCountRequest(BaseModel):
    """Count native inputs without applying compatibility protocol validation."""

    model_config = ConfigDict(extra="allow", strict=True)

    model: str = Field(min_length=1)
    messages: list[NativeTokenCountMessage]
    system: str | list[dict[str, Any]] | None = None
    tools: list[dict[str, Any]] | None = None


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


class MessagesResponse(BaseModel):
    id: str
    model: str
    role: Literal["assistant"] = "assistant"
    content: list[
        ContentBlockText
        | ContentBlockToolUse
        | ContentBlockThinking
        | ContentBlockRedactedThinking
        | dict[str, Any]
    ]
    type: Literal["message"] = "message"
    stop_reason: (
        Literal["end_turn", "max_tokens", "stop_sequence", "tool_use"] | None
    ) = None
    stop_sequence: str | None = None
    usage: Usage
