"""Choice-scoped Chat call accumulation; only source termination seals calls."""

import json
import re
import uuid
from collections.abc import Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

import json5

from ..failures import ExecutionFailure, FailureKind
from ..openai_tool_names import OpenAIToolNameCodec
from ..stream_recovery import SourceRecoverySnapshot, StreamFailureContext
from ..tool_call_buffer import OrderedToolCallBuffer, RetentionBudget
from .response import chat_failure


class AmbiguousToolCallIdentityError(ExecutionFailure):
    """No unique upstream call owns a fragment."""

    def __init__(
        self,
        message: str,
        *,
        kind: FailureKind = FailureKind.UPSTREAM,
        status_code: int = 502,
        retryable: bool = False,
        stream_context: StreamFailureContext | None = None,
    ) -> None:
        super().__init__(
            kind,
            status_code,
            message,
            retryable,
            stream_context
            or StreamFailureContext(
                SourceRecoverySnapshot(unsafe_reason="ambiguous_tool_identity")
            ),
        )


@dataclass(slots=True)
class _Identity:
    index: int | None = None
    tool_id: str | None = None


class ToolCallIdentityResolver:
    def __init__(self, budget: RetentionBudget | None = None) -> None:
        self._calls: list[_Identity] = []
        self._budget = budget

    def resolve(self, raw_index: object, raw_id: object) -> tuple[int, str | None]:
        index = (
            raw_index
            if isinstance(raw_index, int)
            and not isinstance(raw_index, bool)
            and raw_index >= 0
            else None
        )
        tool_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else None
        if index is None and tool_id is None:
            raise AmbiguousToolCallIdentityError(
                "Tool fragment has neither a usable index nor an ID."
            )
        matches = [
            slot
            for slot, call in enumerate(self._calls)
            if (index is None or call.index in (None, index))
            and (tool_id is None or call.tool_id in (None, tool_id))
        ]
        if not any(
            (index is not None and self._calls[slot].index == index)
            or (tool_id is not None and self._calls[slot].tool_id == tool_id)
            for slot in matches
        ):
            matches = []
        if len(matches) > 1:
            raise AmbiguousToolCallIdentityError(
                "Tool fragment has ambiguous identity."
            )
        if matches:
            slot = matches[0]
        else:
            slot = len(self._calls)
            if self._budget is not None:
                self._budget.add(32)
            self._calls.append(_Identity())
        call = self._calls[slot]
        if index is not None:
            call.index = index
        if tool_id is not None:
            if self._budget is not None and call.tool_id is None:
                self._budget.add(len(tool_id.encode("utf-8")), 0)
            call.tool_id = tool_id
        return slot, call.tool_id


@dataclass(frozen=True, slots=True)
class CompletedChatCall:
    choice: int
    index: int
    body: dict[str, Any]
    envelope: dict[str, Any]
    extensions: tuple[dict[str, Any], ...] = ()


@dataclass(slots=True)
class _PendingCall:
    choice: int
    index: int
    envelope: dict[str, Any]
    body: dict[str, Any] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)
    extensions: list[dict[str, Any]] = field(default_factory=list)
    kind: str = "function"
    completed: CompletedChatCall | None = None

    def add(self, fragment: Mapping[str, Any], *, tool_id: str | None) -> None:
        if isinstance(fragment.get("custom"), Mapping):
            self.kind = "custom"
        function = fragment.get(self.kind) or {}
        if name := function.get("name"):
            if not isinstance(name, str):
                raise chat_failure("Tool name fragment must be a string")
            self.names.append(name)
        arguments = function.get("input" if self.kind == "custom" else "arguments")
        if arguments is not None:
            if not isinstance(arguments, str):
                raise chat_failure("Tool argument fragment must be a string")
            self.arguments.append(arguments)
        if tool_id is not None:
            self.body["id"] = tool_id
        if fragment.get("type") is not None:
            self.body["type"] = fragment["type"]
        extra = {
            key: deepcopy(value)
            for key, value in fragment.items()
            if key not in {"index", "id", "type", "function", "custom"}
            and value is not None
        }
        function_extra = {
            key: deepcopy(value)
            for key, value in function.items()
            if key not in {"name", "arguments", "input"} and value is not None
        }
        if function_extra:
            extra[self.kind] = function_extra
        if extra:
            self.extensions.append(extra)

    def seal(self) -> None:
        name = "".join(self.names)
        if not name.strip():
            raise chat_failure("Completed tool call has no name")
        body = {
            **self.body,
            "type": self.body.get("type", self.kind),
            self.kind: {
                "name": name,
                "input" if self.kind == "custom" else "arguments": "".join(
                    self.arguments
                ),
            },
        }
        # Keep the ordinary single metadata snapshot readily available to presenters.
        # Distinct fragment-associated snapshots also remain available to native output.
        for extra in self.extensions:
            for key, value in extra.items():
                if key == self.kind:
                    body[self.kind].update(value)
                else:
                    body[key] = value
        self.completed = CompletedChatCall(
            self.choice, self.index, body, self.envelope, tuple(self.extensions)
        )


type ChatSourceOutput = dict[str, Any] | CompletedChatCall


@dataclass(slots=True)
class _NativeGroup:
    frames: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CompletedChatBatch:
    frames: tuple[dict[str, Any], ...]


class ChatToolCallBuffer:
    def __init__(
        self, *, budget: RetentionBudget | None = None, native: bool = False
    ) -> None:
        self._buffer = OrderedToolCallBuffer[
            dict[str, Any] | _PendingCall | _NativeGroup
        ](budget)
        self._identities: dict[int, ToolCallIdentityResolver] = {}
        self._calls: dict[tuple[int, int], _PendingCall] = {}
        self._finished: dict[int, tuple[Any, Any]] = {}
        self._refused_choices: set[int] = set()
        self._native = native
        self._native_group: _NativeGroup | None = None

    def feed(
        self, payload: Mapping[str, Any]
    ) -> list[ChatSourceOutput | CompletedChatBatch]:
        choices = payload.get("choices") or []
        active = []
        seen = set()
        for choice in choices:
            index = choice.get("index", 0)
            if not isinstance(index, int) or isinstance(index, bool) or index < 0:
                raise chat_failure("Invalid Chat choice index")
            if index in seen:
                raise chat_failure("Chat chunk repeated a choice index")
            seen.add(index)
            if index in self._finished:
                if not isinstance(
                    payload.get("usage"), Mapping
                ) or not _accounting_choice(choice, self._finished[index]):
                    raise chat_failure("Chat choice changed after completion")
            else:
                active.append(choice)
        if len(active) != len(choices):
            # Completion belongs to the choice; final accounting belongs to the
            # response. Downstream consumers already accept usage-only chunks.
            payload = {**payload, "choices": active}
        if self._native:
            return [
                output
                for part in _native_parts(payload)
                for output in self._feed_native(part)
            ]
        envelope = {
            key: deepcopy(value) for key, value in payload.items() if key != "choices"
        }
        choices = payload.get("choices") or []
        if not choices:
            self._append(dict(payload))
        for position, choice in enumerate(choices):
            choice_index = choice.get("index", 0)
            if choice_index in self._finished:
                raise chat_failure("Chat choice changed after completion")
            delta = dict(choice.get("delta") or {})
            calls = delta.pop("tool_calls", None) or []
            if delta.get("refusal"):
                self._refused_choices.add(choice_index)
            if choice_index in self._refused_choices:
                calls = ()
            finish = choice.get("finish_reason")
            ordinary = {**choice, "delta": delta, "finish_reason": None}
            if delta or any(
                key not in {"index", "delta", "finish_reason"} and value is not None
                for key, value in choice.items()
            ):
                self._append({**envelope, "choices": [ordinary]})
            elif position == 0 and (
                envelope.get("usage") is not None
                or any(
                    key
                    not in {
                        "id",
                        "object",
                        "created",
                        "model",
                        "system_fingerprint",
                        "service_tier",
                        "usage",
                    }
                    for key in envelope
                )
            ):
                self._append({**envelope, "choices": []})
            for fragment in calls:
                resolver = self._identities.setdefault(
                    choice_index, ToolCallIdentityResolver(self._buffer.budget)
                )
                slot, tool_id = resolver.resolve(
                    fragment.get("index"), fragment.get("id")
                )
                key = (choice_index, slot)
                if key not in self._calls:
                    base = {
                        key: value
                        for key, value in envelope.items()
                        if key
                        in {
                            "id",
                            "object",
                            "created",
                            "model",
                            "system_fingerprint",
                            "service_tier",
                        }
                    }
                    call = _PendingCall(choice_index, slot, base)
                    self._buffer.reserve(key, call)
                    self._calls[key] = call
                self._buffer.grow(key, _size(fragment))
                self._calls[key].add(fragment, tool_id=tool_id)
            if finish is not None:
                self._finish_choice(choice)
                self._append(
                    {
                        **envelope,
                        "choices": [{**choice, "delta": {}, "finish_reason": finish}],
                    }
                )
        return self._drain()

    def _feed_native(
        self, payload: Mapping[str, Any]
    ) -> list[ChatSourceOutput | CompletedChatBatch]:
        data = deepcopy(dict(payload))
        has_calls = any(
            (choice.get("delta") or {}).get("tool_calls")
            for choice in data.get("choices", [])
        )
        if self._native_group is None and not has_calls:
            for choice in data.get("choices", []):
                if choice.get("finish_reason") is not None:
                    self._remember_finish(choice)
            return [data]
        if self._native_group is None:
            self._native_group = _NativeGroup()
            self._buffer.reserve("native", self._native_group)
        self._buffer.grow("native", _size(data))
        self._native_group.frames.append(data)
        for choice in data.get("choices", []):
            choice_index = choice.get("index", 0)
            if choice_index in self._finished:
                raise chat_failure("Chat choice changed after completion")
            for fragment in (choice.get("delta") or {}).get("tool_calls") or []:
                resolver = self._identities.setdefault(
                    choice_index, ToolCallIdentityResolver(self._buffer.budget)
                )
                slot, tool_id = resolver.resolve(
                    fragment.get("index"), fragment.get("id")
                )
                key = (choice_index, slot)
                if key not in self._calls:
                    self._calls[key] = _PendingCall(choice_index, slot, {})
                self._buffer.grow("native", 0)
                self._calls[key].add(fragment, tool_id=tool_id)
                fragment["index"] = slot
            reason = choice.get("finish_reason")
            if reason is not None:
                if reason in {"stop", "tool_calls"}:
                    for (owner, _), call in self._calls.items():
                        if owner == choice_index:
                            call.seal()
                self._remember_finish(choice)
        if all(choice in self._finished for choice, _ in self._calls):
            self._complete_native_group()
        return self._drain()

    def _complete_native_group(self) -> None:
        group = self._native_group
        if group is None:
            return
        identities: set[tuple[int, str]] = set()
        for call in self._calls.values():
            if call.completed is None:
                continue
            identity = call.completed.body.get("id")
            if not isinstance(identity, str) or not identity.strip():
                raise AmbiguousToolCallIdentityError(
                    "Completed native Chat call requires an ID"
                )
            key = (call.choice, identity)
            if key in identities:
                raise AmbiguousToolCallIdentityError(
                    "Native Chat calls share an execution ID"
                )
            identities.add(key)
        seen: set[tuple[int, int]] = set()
        for data in group.frames:
            for choice in data.get("choices", []):
                delta = choice.get("delta") or {}
                fragments = delta.get("tool_calls")
                if fragments is None:
                    continue
                retained = []
                dropped = any(
                    self._calls[(choice.get("index", 0), fragment["index"])].completed
                    is None
                    for fragment in fragments
                )
                opaque_envelope = any(
                    key
                    not in {
                        "id",
                        "object",
                        "created",
                        "model",
                        "system_fingerprint",
                        "service_tier",
                        "usage",
                        "choices",
                    }
                    for key in data
                )
                opaque_envelope |= any(
                    key not in {"index", "delta", "finish_reason", "logprobs"}
                    for key in choice
                )
                opaque_envelope |= any(
                    key
                    not in {
                        "role",
                        "content",
                        "reasoning",
                        "reasoning_content",
                        "reasoning_details",
                        "refusal",
                        "tool_calls",
                    }
                    for key in delta
                )
                if dropped and opaque_envelope:
                    raise AmbiguousToolCallIdentityError(
                        "Cannot separate unfinished calls from an opaque native Chat envelope"
                    )
                for fragment in fragments:
                    key = (choice.get("index", 0), fragment["index"])
                    call = self._calls[key]
                    if call.completed is None:
                        continue
                    function = fragment.get(call.kind)
                    if key not in seen:
                        if not isinstance(function, dict):
                            function = fragment[call.kind] = {}
                        function["name"] = call.completed.body[call.kind]["name"]
                        if call.completed.body.get("id"):
                            fragment["id"] = call.completed.body["id"]
                        seen.add(key)
                    elif isinstance(function, dict):
                        function.pop("name", None)
                    if fragment.get("id") != call.completed.body["id"]:
                        fragment.pop("id", None)
                    retained.append(fragment)
                if retained:
                    delta["tool_calls"] = retained
                else:
                    delta.pop("tool_calls", None)
        self._buffer.complete("native")
        self._native_group = None
        self._calls.clear()

    def _append(self, value: dict[str, Any]) -> None:
        self._buffer.append(deepcopy(value), size=_size(value))

    def _finish_choice(self, choice: Mapping[str, Any]) -> None:
        index = choice.get("index", 0)
        keys = [key for key in self._calls if key[0] == index]
        reason = choice.get("finish_reason")
        if reason in {"stop", "tool_calls"} and index not in self._refused_choices:
            for key in keys:
                self._calls[key].seal()
            for key in keys:
                self._buffer.complete(key)
        else:
            for key in keys:
                self._buffer.discard(key)
                del self._calls[key]
        self._refused_choices.discard(index)
        self._remember_finish(choice)

    def _remember_finish(self, choice: Mapping[str, Any]) -> None:
        markers = (choice.get("finish_reason"), choice.get("native_finish_reason"))
        self._buffer.budget.add(32 + _size(markers))
        self._finished[choice.get("index", 0)] = deepcopy(markers)

    def _drain(self) -> list[ChatSourceOutput | CompletedChatBatch]:
        result: list[ChatSourceOutput | CompletedChatBatch] = []
        for item in self._buffer.drain():
            if isinstance(item, _PendingCall):
                assert item.completed is not None
                result.append(item.completed)
                del self._calls[(item.choice, item.index)]
            elif isinstance(item, _NativeGroup):
                result.append(CompletedChatBatch(tuple(item.frames)))
            else:
                result.append(item)
        return result

    def abandon(self) -> list[ChatSourceOutput | CompletedChatBatch]:
        if self._native:
            self._complete_native_group()
            return self._drain()
        self._buffer.discard_pending()
        result = self._drain()
        self._calls.clear()
        return result


def _accounting_choice(choice: Mapping[str, Any], finished: tuple[Any, Any]) -> bool:
    """Only discard fields that repeat completion or carry no choice content."""
    if (
        choice.get("finish_reason") != finished[0]
        or choice.get("native_finish_reason") not in (None, finished[1])
        or choice.get("logprobs") is not None
        or choice.keys()
        - {"index", "delta", "finish_reason", "native_finish_reason", "logprobs"}
    ):
        return False
    delta = choice.get("delta")
    if not isinstance(delta, Mapping):
        return False
    for key, value in delta.items():
        if key == "role":
            empty = value in (None, "assistant")
        elif key in {"content", "reasoning", "reasoning_content", "refusal"}:
            empty = value in (None, "")
        elif key in {"reasoning_details", "tool_calls"}:
            empty = value is None or value == []
        elif key in {"function_call", "audio"}:
            empty = value is None
        else:
            return False
        if not empty:
            return False
    return True


def _native_parts(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Separate standard content from calls without guessing opaque associations."""
    data = dict(payload)
    choices = data.get("choices") or []
    if not any((choice.get("delta") or {}).get("tool_calls") for choice in choices):
        return [data]
    if any(
        key
        not in {
            "id",
            "object",
            "created",
            "model",
            "system_fingerprint",
            "service_tier",
            "usage",
            "choices",
        }
        for key in data
    ) or any(
        any(
            key not in {"index", "delta", "finish_reason", "logprobs"} for key in choice
        )
        or any(
            key
            not in {
                "role",
                "content",
                "reasoning",
                "reasoning_content",
                "reasoning_details",
                "refusal",
                "tool_calls",
            }
            for key in (choice.get("delta") or {})
        )
        for choice in choices
    ):
        return [data]
    envelope = {key: value for key, value in data.items() if key != "choices"}
    base = {
        key: value
        for key, value in envelope.items()
        if key in {"id", "object", "created", "model"}
    }
    result: list[dict[str, Any]] = []
    for choice in choices:
        delta = dict(choice.get("delta") or {})
        calls = delta.pop("tool_calls", None)
        if not calls:
            result.append({**(base if result else envelope), "choices": [choice]})
            continue
        if delta or choice.get("logprobs") is not None:
            ordinary = {**choice, "delta": delta, "finish_reason": None}
            result.append({**(base if result else envelope), "choices": [ordinary]})
        tool_choice = {key: value for key, value in choice.items() if key != "logprobs"}
        tool_choice["delta"] = {"tool_calls": calls}
        result.append({**(base if result else envelope), "choices": [tool_choice]})
    return result


_MARKDOWN_FENCE_RE = re.compile(
    r"^\s*```(?:json|JSON)?\s*\r?\n?(.*?)\r?\n?\s*```\s*$",
    re.DOTALL,
)


def _strip_markdown_fences(text: str) -> tuple[str, bool]:
    """Strip outer ```json ... ``` markdown code fences if present."""
    match = _MARKDOWN_FENCE_RE.match(text)
    if match is not None:
        return match.group(1).strip(), True
    return text, False


def _remove_trailing_commas(text: str) -> tuple[str, bool]:
    """Remove trailing commas before `}` or `]` outside of JSON string literals."""
    out: list[str] = []
    in_string = False
    escape = False
    modified = False
    length = len(text)
    i = 0
    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < length and text[j] in " \t\r\n":
                j += 1
            if j < length and text[j] in "}]":
                modified = True
                i += 1
                continue

        out.append(ch)
        i += 1
    return ("".join(out) if modified else text), modified


def _escape_raw_string_controls(text: str) -> tuple[str, bool]:
    """Escape unescaped literal newlines, CRs, and tabs inside JSON string literals."""
    out: list[str] = []
    in_string = False
    escape = False
    modified = False
    for ch in text:
        if in_string:
            if escape:
                out.append(ch)
                escape = False
            elif ch == "\\":
                out.append(ch)
                escape = True
            elif ch == '"':
                out.append(ch)
                in_string = False
            elif ch == "\n":
                out.append("\\n")
                modified = True
            elif ch == "\r":
                out.append("\\r")
                modified = True
            elif ch == "\t":
                out.append("\\t")
                modified = True
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return ("".join(out) if modified else text), modified


def _parse_lenient_json(raw: str) -> tuple[Any, bool, bool]:
    """Return ``(parsed, text_repaired, ok)`` using staged JSON and json5 repair."""
    try:
        parsed = json.loads(raw)
        json.dumps(parsed, allow_nan=False)
        return parsed, False, True
    except (ValueError, TypeError, RecursionError):
        pass

    candidate, fenced = _strip_markdown_fences(raw)
    candidate, comma_fixed = _remove_trailing_commas(candidate)
    candidate, controls_fixed = _escape_raw_string_controls(candidate)
    text_repaired = fenced or comma_fixed or controls_fixed

    try:
        parsed = json.loads(candidate)
        json.dumps(parsed, allow_nan=False)
        return parsed, text_repaired, True
    except (ValueError, TypeError, RecursionError):
        pass

    try:
        parsed = json5.loads(candidate)
        json.dumps(parsed, allow_nan=False)
        return parsed, True, True
    except (ValueError, TypeError, RecursionError):
        return None, False, False


def _resolve_schema(
    prop_schema: Mapping[str, Any] | None,
    root_schema: Mapping[str, Any] | None,
    _seen_refs: frozenset[str] = frozenset(),
) -> Mapping[str, Any] | None:
    """Resolve local ``$ref`` pointers (e.g. ``#/$defs/...``) against ``root_schema``."""
    if not isinstance(prop_schema, Mapping):
        return None
    ref = prop_schema.get("$ref")
    if (
        isinstance(ref, str)
        and ref.startswith("#/")
        and root_schema is not None
        and ref not in _seen_refs
    ):
        node: Any = root_schema
        for token in ref[2:].split("/"):
            key = token.replace("~1", "/").replace("~0", "~")
            if isinstance(node, Mapping) and key in node:
                node = node[key]
            else:
                node = None
                break
        if isinstance(node, Mapping):
            resolved = _resolve_schema(node, root_schema, _seen_refs | {ref})
            if resolved is not None:
                merged = {k: v for k, v in prop_schema.items() if k != "$ref"}
                if merged:
                    return {**resolved, **merged}
                return resolved
    return prop_schema


def _schema_expected_types(
    prop_schema: Mapping[str, Any],
    root_schema: Mapping[str, Any] | None = None,
    _seen_refs: frozenset[str] = frozenset(),
) -> set[str]:
    """Extract declared JSON Schema types across ``$ref``, ``anyOf``, ``oneOf``, and ``allOf``."""
    ref = prop_schema.get("$ref")
    if isinstance(ref, str) and ref in _seen_refs:
        return set()
    next_seen = _seen_refs | {ref} if isinstance(ref, str) else _seen_refs
    resolved = _resolve_schema(prop_schema, root_schema, _seen_refs) or prop_schema

    raw_type = resolved.get("type")
    types: set[str] = set()
    if isinstance(raw_type, str):
        types.add(raw_type)
    elif isinstance(raw_type, list):
        types.update(item for item in raw_type if isinstance(item, str))
    for combiner in ("anyOf", "oneOf", "allOf"):
        branches = resolved.get(combiner)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, Mapping):
                    types.update(
                        _schema_expected_types(branch, root_schema, next_seen)
                    )
    return types


def _schema_object_properties(
    prop_schema: Mapping[str, Any],
    root_schema: Mapping[str, Any] | None = None,
    _seen_refs: frozenset[str] = frozenset(),
) -> dict[str, Mapping[str, Any]]:
    """Collect property schemas across direct objects and nested ``$ref``/``anyOf``/``oneOf``/``allOf``."""
    ref = prop_schema.get("$ref")
    if isinstance(ref, str) and ref in _seen_refs:
        return {}
    next_seen = _seen_refs | {ref} if isinstance(ref, str) else _seen_refs
    resolved = _resolve_schema(prop_schema, root_schema, _seen_refs) or prop_schema
    collected: dict[str, Mapping[str, Any]] = {}
    props = resolved.get("properties")
    if isinstance(props, Mapping):
        for key, sub in props.items():
            if isinstance(sub, Mapping):
                collected[key] = sub
    for combiner in ("anyOf", "oneOf", "allOf"):
        branches = resolved.get(combiner)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, Mapping):
                    for key, sub in _schema_object_properties(
                        branch, root_schema, next_seen
                    ).items():
                        collected.setdefault(key, sub)
    return collected


def _schema_items_schema(
    prop_schema: Mapping[str, Any],
    root_schema: Mapping[str, Any] | None = None,
    _seen_refs: frozenset[str] = frozenset(),
) -> Mapping[str, Any] | None:
    """Resolve array ``items`` schema across ``$ref``, ``anyOf``, ``oneOf``, and ``allOf``."""
    ref = prop_schema.get("$ref")
    if isinstance(ref, str) and ref in _seen_refs:
        return None
    next_seen = _seen_refs | {ref} if isinstance(ref, str) else _seen_refs
    resolved = _resolve_schema(prop_schema, root_schema, _seen_refs) or prop_schema
    items = resolved.get("items")
    if isinstance(items, Mapping):
        return items
    for combiner in ("anyOf", "oneOf", "allOf"):
        branches = resolved.get(combiner)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, Mapping):
                    sub = _schema_items_schema(branch, root_schema, next_seen)
                    if sub is not None:
                        return sub
    return None


def _coerce_value_by_schema(
    value: Any,
    prop_schema: Mapping[str, Any] | None,
    *,
    root_schema: Mapping[str, Any] | None = None,
) -> tuple[Any, bool]:
    """Coerce stringified booleans/integers/numbers/arrays/objects when expected by schema."""
    resolved = _resolve_schema(prop_schema, root_schema)
    if resolved is None:
        return value, False

    expected_types = _schema_expected_types(resolved, root_schema)

    if isinstance(value, str) and "string" not in expected_types:
        stripped = value.strip()
        if "boolean" in expected_types:
            lowered = stripped.lower()
            if lowered == "true":
                return True, True
            if lowered == "false":
                return False, True
        if "integer" in expected_types:
            try:
                if stripped and (
                    stripped.isdigit()
                    or (stripped[0] in "+-" and stripped[1:].isdigit())
                ):
                    return int(stripped), True
            except ValueError:
                pass
        if "number" in expected_types:
            try:
                if stripped and (
                    stripped.isdigit()
                    or (stripped[0] in "+-" and stripped[1:].isdigit())
                ):
                    return int(stripped), True
                parsed_float = float(stripped)
                if parsed_float == parsed_float and parsed_float not in (
                    float("inf"),
                    float("-inf"),
                ):
                    return parsed_float, True
            except ValueError:
                pass
        if "array" in expected_types:
            parsed_arr, _, ok = _parse_lenient_json(stripped)
            if ok and isinstance(parsed_arr, list):
                value = parsed_arr
                coerced, _ = _coerce_value_by_schema(
                    value, resolved, root_schema=root_schema
                )
                return coerced, True
        if "object" in expected_types:
            parsed_obj, _, ok = _parse_lenient_json(stripped)
            if ok and isinstance(parsed_obj, dict):
                value = parsed_obj
                coerced, _ = _coerce_value_by_schema(
                    value, resolved, root_schema=root_schema
                )
                return coerced, True

    if isinstance(value, dict):
        properties = _schema_object_properties(resolved, root_schema)
        if properties:
            coerced_dict: dict[str, Any] = {}
            changed = False
            for k, v in value.items():
                sub_schema = properties.get(k)
                new_v, sub_changed = _coerce_value_by_schema(
                    v,
                    sub_schema if isinstance(sub_schema, Mapping) else None,
                    root_schema=root_schema,
                )
                coerced_dict[k] = new_v
                changed = changed or sub_changed
            return (coerced_dict if changed else value), changed

    if isinstance(value, list):
        items_schema = _schema_items_schema(resolved, root_schema)
        if items_schema is not None:
            coerced_list: list[Any] = []
            changed = False
            for item in value:
                new_item, sub_changed = _coerce_value_by_schema(
                    item, items_schema, root_schema=root_schema
                )
                coerced_list.append(new_item)
                changed = changed or sub_changed
            return (coerced_list if changed else value), changed

    return value, False


def _fallback_wrap_non_dict(
    parsed: Any, input_schema: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Coerce a non-dict JSON argument value into a JSON object when schema/protocol requires it."""
    if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], dict):
        return parsed[0]
    if isinstance(input_schema, Mapping):
        required = input_schema.get("required")
        properties = input_schema.get("properties")
        if isinstance(required, list) and len(required) == 1 and isinstance(required[0], str):
            return {required[0]: parsed}
        if isinstance(properties, Mapping) and len(properties) == 1:
            only_key = next(iter(properties))
            if isinstance(only_key, str):
                return {only_key: parsed}
    return {"value": parsed}


def repair_tool_arguments(
    argument_json: str,
    input_schema: Mapping[str, Any] | None = None,
    *,
    allow_non_dict: bool = False,
) -> str:
    """Non-destructively repair common local-LLM tool JSON quirks.

    - Normalizes empty/whitespace arguments to ``"{}"``.
    - Strips accidental markdown code fences (`` ```json ... ``` ``).
    - Removes trailing commas before ``}`` or ``]``.
    - Escapes unescaped raw newlines/CRs/tabs inside string literals.
    - Falls back to ``json5.loads`` for single quotes, unquoted keys, and comments.
    - Unwraps double-encoded JSON strings and stringified arrays/objects.
    - Coerces values recursively against ``input_schema`` (including ``$ref``, ``anyOf``, ``oneOf``).
    - Falls back cleanly when a non-dict JSON value is produced where an object is required.
    """
    if not isinstance(argument_json, str):
        return "{}"
    if not argument_json.strip():
        return "{}"

    parsed, text_repaired, ok = _parse_lenient_json(argument_json)
    if not ok:
        return argument_json

    if isinstance(parsed, str):
        unwrapped, _, inner_ok = _parse_lenient_json(parsed.strip())
        if inner_ok and isinstance(unwrapped, (dict, list)):
            parsed = unwrapped
            text_repaired = True

    if not allow_non_dict and not isinstance(parsed, dict):
        parsed = _fallback_wrap_non_dict(parsed, input_schema)
        text_repaired = True

    coerced_changed = False
    if input_schema is not None:
        parsed, coerced_changed = _coerce_value_by_schema(
            parsed, input_schema, root_schema=input_schema
        )

    if not text_repaired and not coerced_changed:
        return argument_json

    return json.dumps(parsed, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class ExtractedTextToolCall:
    """One tool invocation extracted from a text stream (e.g. ``<tool_call>`` or ``[TOOL_CALLS]``)."""

    name: str
    arguments: str


_FENCE_LINE_RE = re.compile(r"```+|~~~+")
_TOOL_CALL_BLOCK_RE = re.compile(
    r"<tool_call\b[^>]*>(.*?)</tool_call>", re.DOTALL | re.IGNORECASE
)
_XML_FUNCTION_CALL_RE = re.compile(
    r"<function=([A-Za-z0-9_.:-]+)\s*>(.*?)(?:</function>|$)",
    re.DOTALL | re.IGNORECASE,
)
_XML_PARAM_RE = re.compile(
    r"<parameter=([A-Za-z0-9_.:-]+)\s*>(.*?)</parameter>",
    re.DOTALL | re.IGNORECASE,
)


def _parse_tool_call_payload(
    raw_payload: str,
    *,
    allowed_names: Collection[str] | None = None,
    tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[ExtractedTextToolCall]:
    text = raw_payload.strip()
    if not text:
        return []
    text, _ = _strip_markdown_fences(text)

    calls: list[ExtractedTextToolCall] = []
    parsed, _, ok = _parse_lenient_json(text)
    if ok:
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if not isinstance(item, Mapping):
                continue
            fn = item.get("function") if isinstance(item.get("function"), Mapping) else item
            raw_name = fn.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            name = raw_name.strip()
            if allowed_names is not None and name not in allowed_names:
                continue
            raw_args = (
                fn.get("arguments")
                if "arguments" in fn
                else fn.get("parameters", fn.get("input", {}))
            )
            args_str = (
                raw_args
                if isinstance(raw_args, str)
                else json.dumps(raw_args if raw_args is not None else {}, ensure_ascii=False)
            )
            schema = tool_schemas.get(name) if tool_schemas is not None else None
            calls.append(
                ExtractedTextToolCall(
                    name=name,
                    arguments=repair_tool_arguments(args_str, input_schema=schema),
                )
            )
        if calls:
            return calls

    # Fallback: Qwen/Hermes XML <function=Name><parameter=k>v</parameter></function>
    fn_match = _XML_FUNCTION_CALL_RE.search(text)
    if fn_match is not None:
        name = fn_match.group(1).strip()
        if allowed_names is None or name in allowed_names:
            body = fn_match.group(2)
            params = {
                m.group(1).strip(): m.group(2).strip()
                for m in _XML_PARAM_RE.finditer(body)
            }
            schema = tool_schemas.get(name) if tool_schemas is not None else None
            calls.append(
                ExtractedTextToolCall(
                    name=name,
                    arguments=repair_tool_arguments(
                        json.dumps(params, ensure_ascii=False), input_schema=schema
                    ),
                )
            )
    return calls


def _extract_balanced_json_span(text: str, start_idx: int) -> tuple[str, int] | None:
    """Return ``(json_slice, end_idx)`` for ``{...}`` or ``[...]`` starting at ``start_idx``."""
    if start_idx >= len(text) or text[start_idx] not in "{[":
        return None
    open_ch = text[start_idx]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_string = False
    escape = False
    quote_ch = ""
    i = start_idx
    while i < len(text):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote_ch:
                in_string = False
        else:
            if ch in ('"', "'"):
                in_string = True
                quote_ch = ch
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start_idx : i + 1], i + 1
        i += 1
    return None


def _parse_mistral_tool_calls_at(
    text: str,
    marker_end: int,
    *,
    allowed_names: Collection[str] | None = None,
    tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[ExtractedTextToolCall], int] | None:
    """Parse ``[TOOL_CALLS]`` array or ``[TOOL_CALLS]ToolName[ARGS]{...}`` starting at ``marker_end``."""
    idx = marker_end
    n = len(text)
    while idx < n and text[idx] in " \t\r\n":
        idx += 1
    if idx >= n:
        return None

    # Format 1: [TOOL_CALLS][{"name": ..., "arguments": ...}]
    if text[idx] in "[{":
        span = _extract_balanced_json_span(text, idx)
        if span is None:
            return None
        json_text, end_idx = span
        calls = _parse_tool_call_payload(
            json_text, allowed_names=allowed_names, tool_schemas=tool_schemas
        )
        return (calls, end_idx) if calls else None

    # Format 2: [TOOL_CALLS]ToolName[ARGS]{...} or [TOOL_CALLS]ToolName{...}
    name_match = re.match(r"([A-Za-z0-9_.:-]+)", text[idx:])
    if name_match is None:
        return None
    name = name_match.group(1)
    cursor = idx + name_match.end()
    if text[cursor:].startswith("[ARGS]"):
        cursor += len("[ARGS]")
    while cursor < n and text[cursor] in " \t\r\n":
        cursor += 1
    if cursor >= n or text[cursor] != "{":
        return None
    span = _extract_balanced_json_span(text, cursor)
    if span is None:
        return None
    json_text, end_idx = span
    if allowed_names is not None and name not in allowed_names:
        return None
    schema = tool_schemas.get(name) if tool_schemas is not None else None
    return (
        [
            ExtractedTextToolCall(
                name=name,
                arguments=repair_tool_arguments(json_text, input_schema=schema),
            )
        ],
        end_idx,
    )


class TextToolCallExtractor:
    """Streaming extractor for ``<tool_call>{...}</tool_call>`` and ``[TOOL_CALLS]`` emissions.

    Code-fence-aware: never interprets ``<tool_call>`` or ``[TOOL_CALLS]`` inside
    Markdown `` ``` `` or `` ~~~ `` code blocks.
    """

    def __init__(
        self,
        *,
        allowed_names: Collection[str] | None = None,
        tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
        enabled: bool = True,
    ) -> None:
        self._enabled = enabled
        self._allowed_names = frozenset(allowed_names) if allowed_names is not None else None
        self._tool_schemas = tool_schemas
        self._buffer = ""
        self._in_code_fence: str | None = None

    def feed(self, text: str) -> list[tuple[str, str | ExtractedTextToolCall]]:
        """Feed visible text and emit ordered ``("text", str)`` or ``("tool", ExtractedTextToolCall)`` items."""
        if not text:
            return []
        if not self._enabled:
            return [("text", text)]
        self._buffer += text
        return self._drain(final=False)

    def flush(self) -> list[tuple[str, str | ExtractedTextToolCall]]:
        """Flush buffered text at stream end, emitting remaining partial markers as literal text."""
        if not self._buffer:
            return []
        if not self._enabled:
            out = [("text", self._buffer)]
            self._buffer = ""
            return out
        return self._drain(final=True)

    def _drain(self, *, final: bool) -> list[tuple[str, str | ExtractedTextToolCall]]:
        items: list[tuple[str, str | ExtractedTextToolCall]] = []
        while self._buffer:
            if self._in_code_fence is not None:
                fence = self._in_code_fence
                end_idx = self._buffer.find(fence)
                if end_idx != -1:
                    close_pos = end_idx + len(fence)
                    while (
                        close_pos < len(self._buffer)
                        and self._buffer[close_pos] == fence[0]
                    ):
                        close_pos += 1
                    emit = self._buffer[:close_pos]
                    self._buffer = self._buffer[close_pos:]
                    self._in_code_fence = None
                    if emit:
                        items.append(("text", emit))
                    continue
                if not final:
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
                        if emit:
                            items.append(("text", emit))
                        break
                items.append(("text", self._buffer))
                self._buffer = ""
                break

            fence_match = _FENCE_LINE_RE.search(self._buffer)
            lt_pos = self._buffer.lower().find("<tool_call")
            bracket_pos = self._buffer.find("[TOOL_CALLS]")

            candidates: list[tuple[int, str]] = []
            if fence_match is not None:
                candidates.append((fence_match.start(), "fence"))
            if lt_pos != -1:
                candidates.append((lt_pos, "xml"))
            if bracket_pos != -1:
                candidates.append((bracket_pos, "mistral"))

            if candidates:
                pos, kind = min(candidates, key=lambda pair: pair[0])
                if kind == "fence":
                    assert fence_match is not None
                    emit = self._buffer[: fence_match.end()]
                    self._buffer = self._buffer[fence_match.end() :]
                    self._in_code_fence = fence_match.group(0)
                    if emit:
                        items.append(("text", emit))
                    continue

                if kind == "xml":
                    close_match = re.search(
                        r"</tool_call\s*>", self._buffer[pos:], re.IGNORECASE
                    )
                    if close_match is None:
                        if pos > 0:
                            items.append(("text", self._buffer[:pos]))
                            self._buffer = self._buffer[pos:]
                        if final:
                            items.append(("text", self._buffer))
                            self._buffer = ""
                        break
                    open_end = self._buffer.find(">", pos)
                    if open_end == -1 or open_end > pos + close_match.start():
                        if pos > 0:
                            items.append(("text", self._buffer[:pos]))
                            self._buffer = self._buffer[pos:]
                        if final:
                            items.append(("text", self._buffer))
                            self._buffer = ""
                        break
                    raw_block_end = pos + close_match.end()
                    inner = self._buffer[open_end + 1 : pos + close_match.start()]
                    parsed_calls = _parse_tool_call_payload(
                        inner,
                        allowed_names=self._allowed_names,
                        tool_schemas=self._tool_schemas,
                    )
                    if parsed_calls:
                        if pos > 0:
                            items.append(("text", self._buffer[:pos]))
                        for call in parsed_calls:
                            items.append(("tool", call))
                        self._buffer = self._buffer[raw_block_end:]
                    else:
                        items.append(("text", self._buffer[:raw_block_end]))
                        self._buffer = self._buffer[raw_block_end:]
                    continue

                # kind == "mistral" ([TOOL_CALLS])
                marker_end = pos + len("[TOOL_CALLS]")
                parsed_mistral = _parse_mistral_tool_calls_at(
                    self._buffer,
                    marker_end,
                    allowed_names=self._allowed_names,
                    tool_schemas=self._tool_schemas,
                )
                if parsed_mistral is None:
                    # Wait for closing bracket/brace if balanced JSON isn't complete yet.
                    if not final and (
                        "{" in self._buffer[marker_end:]
                        or "[" in self._buffer[marker_end:]
                        or len(self._buffer) - marker_end < 64
                    ):
                        if pos > 0:
                            items.append(("text", self._buffer[:pos]))
                            self._buffer = self._buffer[pos:]
                        break
                    items.append(("text", self._buffer[:marker_end]))
                    self._buffer = self._buffer[marker_end:]
                    continue
                calls, consumed_end = parsed_mistral
                if pos > 0:
                    items.append(("text", self._buffer[:pos]))
                for call in calls:
                    items.append(("tool", call))
                self._buffer = self._buffer[consumed_end:]
                continue

            # No complete marker found; hold partial marker suffixes when not final.
            if not final:
                hold_idx: int | None = None
                lower_buf = self._buffer.lower()
                last_lt = lower_buf.rfind("<")
                if last_lt != -1 and "<tool_call".startswith(lower_buf[last_lt:]):
                    hold_idx = last_lt
                last_br = self._buffer.rfind("[")
                if last_br != -1 and "[TOOL_CALLS]".startswith(self._buffer[last_br:]):
                    if hold_idx is None or last_br < hold_idx:
                        hold_idx = last_br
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
                    if hold_idx > 0:
                        items.append(("text", self._buffer[:hold_idx]))
                        self._buffer = self._buffer[hold_idx:]
                    break

            items.append(("text", self._buffer))
            self._buffer = ""
            break
        return items


def extract_text_channel_tool_calls(
    text: str,
    *,
    allowed_names: Collection[str] | None = None,
    tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str, list[ExtractedTextToolCall]]:
    """Extract ``<tool_call>`` and ``[TOOL_CALLS]`` tool calls outside code fences from text."""
    extractor = TextToolCallExtractor(
        allowed_names=allowed_names, tool_schemas=tool_schemas
    )
    events = extractor.feed(text)
    events.extend(extractor.flush())
    visible_parts: list[str] = []
    calls: list[ExtractedTextToolCall] = []
    for kind, item in events:
        if kind == "text" and isinstance(item, str):
            visible_parts.append(item)
        elif kind == "tool" and isinstance(item, ExtractedTextToolCall):
            calls.append(item)
    return "".join(visible_parts), calls


def finalize_chat_call(
    call: CompletedChatCall,
    *,
    codec: OpenAIToolNameCodec,
    aliases: Mapping[str, dict[str, str]],
    reserved_ids: set[str],
    tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
) -> CompletedChatCall:
    metadata = [
        extra["extra_content"] for extra in call.extensions if "extra_content" in extra
    ]
    if metadata and any(value != metadata[0] for value in metadata[1:]):
        raise AmbiguousToolCallIdentityError(
            "This destination cannot preserve multiple distinct call metadata fragments"
        )
    body = deepcopy(call.body)
    kind = "custom" if "custom" in body else "function"
    function = body[kind]
    name = codec.decode(function["name"])
    function["name"] = name
    if kind == "function":
        raw_arguments = function.get("arguments")
        if isinstance(raw_arguments, str):
            repaired = repair_tool_arguments(raw_arguments)
            if mapping := aliases.get(name):
                restored = restore_tool_argument_aliases(repaired, mapping)
                if restored is not None:
                    repaired = restored
            schema = tool_schemas.get(name) if tool_schemas is not None else None
            function["arguments"] = repair_tool_arguments(
                repaired,
                input_schema=schema,
            )
    tool_id = body.get("id")
    if not isinstance(tool_id, str) or not tool_id.strip() or tool_id in reserved_ids:
        tool_id = f"tool_{uuid.uuid4()}"
        while tool_id in reserved_ids:
            tool_id = f"tool_{uuid.uuid4()}"
    body["id"] = tool_id
    reserved_ids.add(tool_id)
    return CompletedChatCall(
        call.choice, call.index, body, call.envelope, call.extensions
    )


def restore_tool_argument_aliases(
    argument_json: str, aliases: Mapping[str, str]
) -> str | None:
    try:
        parsed = json.loads(argument_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return argument_json

    def restore(value: Any) -> Any:
        if isinstance(value, dict):
            return {aliases.get(key, key): restore(item) for key, item in value.items()}
        if isinstance(value, list):
            return [restore(item) for item in value]
        return value

    return json.dumps(restore(parsed))


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
