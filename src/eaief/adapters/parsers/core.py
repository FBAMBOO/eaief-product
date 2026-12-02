"""Bounded lexical and structured parsers for untrusted source records."""

import codecs
import csv
import io
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.model import SourceRecord, TextSegment

MEDIA: dict[str, frozenset[str]] = {
    "text": frozenset({"text/plain"}),
    "markdown": frozenset({"text/markdown"}),
    "html": frozenset({"text/html"}),
    "csv": frozenset({"text/csv"}),
    "json": frozenset({"application/json"}),
    "jsonl": frozenset({"application/jsonl", "application/x-ndjson", "application/jsonlines"}),
    "pdf": frozenset({"application/pdf"}),
    "docx": frozenset({"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}),
    "xlsx": frozenset({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}),
    "pptx": frozenset(
        {"application/vnd.openxmlformats-officedocument.presentationml.presentation"}
    ),
}
Segment = tuple[str, str]


@dataclass(frozen=True)
class ParseLimits:
    """Maximum input bytes, expanded bytes, nesting depth and output segments per document."""

    raw_bytes: int = 1_048_576
    expanded_bytes: int = 4_194_304
    depth: int = 64
    segments: int = 10_000

    def __post_init__(self) -> None:
        if any(
            type(n) is not int or n <= 0
            for n in (self.raw_bytes, self.expanded_bytes, self.depth, self.segments)
        ):
            raise ConfigurationError("Choose positive integer parser limits.")


def media_parts(declaration: str) -> tuple[str, str]:
    """Read a MIME type and its sole optional charset parameter."""
    parts = declaration.split(";")
    name = parts[0].strip().lower()
    if len(parts) == 1:
        return name, "utf-8"
    match = re.fullmatch(r'\s*charset\s*=\s*(?:"([\w.-]+)"|([\w.-]+))\s*', parts[1], re.I)
    if len(parts) != 2 or not match:
        raise InvalidValue("Invalid media type parameters.")
    return name, match[1] or match[2]


def decode_text(raw: bytes, encoding: str, limit: int) -> str:
    """Use strict decoding with a declared text codec or the default UTF-8."""
    try:
        name = codecs.lookup(encoding).name
        if name not in {
            "ascii",
            "utf-8",
            "utf-8-sig",
            "utf-16",
            "utf-16-le",
            "utf-16-be",
            "utf-32",
            "utf-32-le",
            "utf-32-be",
            "iso8859-1",
            "cp1252",
        }:
            raise InvalidValue("Unsupported document charset.")
        text = raw.decode(name, errors="strict")
        if len(text.encode("utf-8")) > limit:
            raise InvalidValue("Decoded document exceeds the byte limit.")
        return text
    except (LookupError, UnicodeError):
        raise InvalidValue("Document cannot be decoded with the declared charset.") from None


def json_depth(text: str, limit: int) -> None:
    """Bound collection nesting before the JSON decoder allocates a tree."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                raise InvalidValue("Document exceeds the nesting limit.")
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise InvalidValue("Malformed JSON document.")


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise InvalidValue("A duplicate JSON key makes its citation ambiguous.")
    return fields


def _nonfinite(_: str) -> object:
    raise InvalidValue("Nonfinite numbers are outside JSON.")


def json_segments(text: str, prefix: str, depth: int) -> Iterator[Segment]:
    json_depth(text, depth)
    # Retain number tokens exactly, including exponent and trailing fractional zeroes.
    data: object = json.loads(
        text, object_pairs_hook=_unique, parse_float=str, parse_int=str, parse_constant=_nonfinite
    )
    stack: list[tuple[str, object]] = [(prefix, data)]
    while stack:
        path, value = stack.pop()
        if isinstance(value, dict):
            for key, item in reversed(value.items()):
                stack.append((path + "/" + key.replace("~", "~0").replace("/", "~1"), item))
        elif isinstance(value, list):
            stack.extend((f"{path}/{i}", value[i]) for i in reversed(range(len(value))))
        else:
            yield path, value if isinstance(value, str) else json.dumps(value)


class HTMLText(HTMLParser):
    """Cite decoded character intervals. Omit inert markup and script/style contents."""

    _void = frozenset(
        "area base br col embed hr img input link meta param source track wbr".split()
    )

    def __init__(self, text: str, limits: ParseLimits) -> None:
        super().__init__(convert_charrefs=False)
        self.document = text
        self.lines = [0, *(match.end() for match in re.finditer("\n", text))]
        self.stack: list[str] = []
        self.parts: list[Segment] = []
        self.limits = limits

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in self._void:
            self.stack.append(tag)
            if len(self.stack) > self.limits.depth:
                raise InvalidValue("Document exceeds the nesting limit.")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # In text/html a slash does not close a script or style element.
        if tag in {"script", "style"}:
            self.handle_starttag(tag, attrs)
            self.set_cdata_mode(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.stack:
            del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag) :]

    def _piece(self, raw: str, text: str) -> None:
        if "script" in self.stack or "style" in self.stack:
            return
        line, offset = self.getpos()
        start = self.lines[line - 1] + offset
        if len(self.parts) >= self.limits.segments:
            raise InvalidValue("Document exceeds the segment limit.")
        self.parts.append((f"chars:{start}:{start + len(raw)}", text))

    def handle_data(self, data: str) -> None:
        self._piece(data, data)

    def _reference(self, body: str) -> None:
        line, offset = self.getpos()
        start = self.lines[line - 1] + offset
        raw = "&" + body
        if self.document.startswith(";", start + len(raw)):
            raw += ";"
        self._piece(raw, unescape(raw))

    def handle_entityref(self, name: str) -> None:
        self._reference(name)

    def handle_charref(self, name: str) -> None:
        self._reference("#" + name)


class DocumentParser:
    """Parse one declared media family with bounded resources and reusable locators."""

    def __init__(self, name: str, limits: ParseLimits, *, delimiter: str = ",") -> None:
        if name not in MEDIA or delimiter not in {",", ";", "\t", "|"}:
            raise ConfigurationError("Unknown parser or CSV delimiter.")
        self.name = name
        self.limits = limits
        self.delimiter = delimiter

    async def supports(self, context: RequestContext, media_type: str) -> bool:
        return media_parts(media_type)[0] in MEDIA[self.name]

    async def parse(self, context: RequestContext, record: SourceRecord) -> tuple[TextSegment, ...]:
        """Return untrusted segments or a redacted problem; failures discard all partial output."""
        if record.snapshot.tenant != context.tenant:
            raise InvalidValue("Foreign source snapshot.")
        if not await self.supports(context, record.media_type):
            raise InvalidValue("Unsupported document media type.")
        raw = record.raw_bytes(self.limits.raw_bytes)
        parts: Iterable[Segment]
        if self.name in {"docx", "xlsx", "pptx", "pdf"}:
            from .documents import binary_segments

            parts = binary_segments(self.name, raw, self.limits)
        else:
            encoding = media_parts(record.media_type)[1]
            text = decode_text(raw, encoding, self.limits.expanded_bytes)
            parts = self._text(text)
        result: list[TextSegment] = []
        seen: set[str] = set()
        size = 0
        try:
            for locator, value in parts:
                if locator in seen:
                    raise InvalidValue("Document contains an ambiguous segment locator.")
                seen.add(locator)
                size += len(value.encode("utf-8"))
                if size > self.limits.expanded_bytes or len(result) >= self.limits.segments:
                    raise InvalidValue("Document exceeds the output limit.")
                result.append(TextSegment(locator=locator, text=value))
        except (csv.Error, ValueError, UnicodeError, RecursionError):
            raise InvalidValue("Malformed document.") from None
        return tuple(result)

    def _text(self, text: str) -> Iterable[Segment]:
        if self.name == "html":
            html = HTMLText(text, self.limits)
            html.feed(text)
            html.close()
            yield from html.parts
        elif self.name == "csv":
            rows = csv.reader(io.StringIO(text, newline=""), delimiter=self.delimiter, strict=True)
            for number, row in enumerate(rows, start=1):
                for column, cell in enumerate(row, start=1):
                    yield f"cell:{number}:{column}", cell
        elif self.name == "json":
            yield from json_segments(text, "json:", self.limits.depth)
        elif self.name == "jsonl":
            for number, line in enumerate(io.StringIO(text, newline=None), start=1):
                yield from json_segments(line, f"line:{number}/json:", self.limits.depth)
        else:
            for number, line in enumerate(text.splitlines(), start=1):
                yield f"line:{number}", line
