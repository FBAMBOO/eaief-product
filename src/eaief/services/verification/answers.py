"""Lossless framing for the structured answer. Spans always address the original UTF-8."""

import json
from dataclasses import dataclass
from typing import Literal, Self, cast

from pydantic import Field, JsonValue, model_validator

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import AnswerSpan, CitedValue, Proposition
from eaief.model.base import Text, Value
from eaief.model.references import GapRef

FORMAT = "eaief.claim-answer"
VERSION = 1


class DeclaredClaim(Value):
    kind: Literal["record", "abstention", "numeric", "entailment"]
    subjects: tuple[Text, ...] = Field(min_length=1)
    predicate: Text
    value: JsonValue
    citations: tuple[CitedValue, ...] = ()
    gap: GapRef | None = None
    operation: Text | None = None
    operands: tuple[CitedValue, ...] = ()
    unit: Text | None = None

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        numeric = {"operation", "operands", "unit"}
        if self.kind != "numeric" and self.model_fields_set & numeric:
            raise InvalidValue("Numeric fields require a numeric proposition.")
        if self.kind != "abstention" and "gap" in self.model_fields_set:
            raise InvalidValue("Only an abstention can cite a gap.")
        if self.kind == "abstention" and self.value is not None:
            raise InvalidValue("An abstention declares absence with a null value.")
        return self

    def proposition(self) -> Proposition:
        return Proposition(
            kind=self.kind,
            value=self.value,
            operation=self.operation,
            operands=self.operands,
            unit=self.unit,
        )


@dataclass(frozen=True)
class AnswerPart:
    span: AnswerSpan
    text: str
    declaration: DeclaredClaim | None


@dataclass(frozen=True)
class ParsedAnswer:
    recognised: bool
    parts: tuple[AnswerPart, ...]


def _unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key.")
    return result


def _constant(value: str) -> None:
    raise ValueError("Invalid JSON number.")


_DECODER = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_constant)


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def space(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \r\t\n":
            self.pos += 1

    def accept(self, value: str) -> bool:
        self.space()
        if self.text.startswith(value, self.pos):
            self.pos += len(value)
            return True
        return False

    def need(self, value: str) -> None:
        if not self.accept(value):
            raise ValueError("Unexpected JSON delimiter.")

    def read(self) -> JsonValue:
        self.space()
        value, self.pos = _DECODER.raw_decode(self.text, self.pos)
        return cast(JsonValue, value)


def _part(value: JsonValue, raw: str, span: AnswerSpan) -> AnswerPart:
    if isinstance(value, dict):
        if set(value) == {"claim"}:
            try:
                declaration = DeclaredClaim.model_validate_json(canonical_json(value["claim"]))
            except InvalidValue:
                pass
            else:
                return AnswerPart(span, raw, declaration)
        if set(value) == {"text"} and isinstance(value["text"], str):
            return AnswerPart(span, value["text"], None)
    return AnswerPart(span, raw, None)


def parse_answer(text: str) -> ParsedAnswer:
    """Unknown framing accounts for the whole answer, including empty or trailing material."""
    reader = _Reader(text)
    fields: dict[str, JsonValue] = {}
    spans: list[tuple[int, int, JsonValue]] = []
    try:
        reader.need("{")
        while True:
            key = reader.read()
            if not isinstance(key, str) or key in fields:
                raise ValueError("Invalid envelope member.")
            reader.need(":")
            if key == "parts":
                fields[key] = None
                reader.need("[")
                if not reader.accept("]"):
                    while True:
                        reader.space()
                        start = reader.pos
                        part = reader.read()
                        # Reject unrepresentable I-JSON even in an undeclared part.
                        canonical_json(part)
                        spans.append((start, reader.pos, part))
                        if reader.accept("]"):
                            break
                        reader.need(",")
            else:
                fields[key] = reader.read()
            if reader.accept("}"):
                break
            reader.need(",")
        reader.space()
        if (
            reader.pos != len(text)
            or set(fields) != {"format", "version", "parts"}
            or fields["format"] != FORMAT
            or type(fields["version"]) is not int
            or fields["version"] != VERSION
            or not spans
        ):
            raise ValueError("Unrecognised answer envelope.")
        parts = []
        previous = offset = 0
        for start, end, value in spans:
            offset += len(text[previous:start].encode())
            raw = text[start:end]
            span = AnswerSpan(start=offset, end=offset + len(raw.encode()))
            parts.append(_part(value, raw, span))
            previous, offset = end, span.end
        return ParsedAnswer(True, tuple(parts))
    except (InvalidValue, ValueError, RecursionError):
        return ParsedAnswer(
            False, (AnswerPart(AnswerSpan(start=0, end=len(text.encode())), text, None),)
        )


def text_origin(raw: bytes, part: AnswerPart) -> int | None:
    """Locate a literal run of submitted text. Escaped text may only be replaced as a whole part."""
    wire = raw[part.span.start : part.span.end]
    value = part.text.encode()
    if wire == value:
        return part.span.start
    reader = _Reader(wire.decode())
    try:
        reader.need("{")
        if reader.read() != "text":
            return None
        reader.need(":")
        reader.space()
        start = reader.pos + 1
        if reader.read() != part.text:
            return None
        if reader.text[start : reader.pos - 1].encode() == value:
            return part.span.start + len(reader.text[:start].encode())
    except ValueError:
        pass
    return None
