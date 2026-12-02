"""Portable parser observations. The author supplies original bytes and independent citations."""

from dataclasses import dataclass

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.model import SourceRecord, TextSegment
from eaief.ports.adapters import Parser


@dataclass(frozen=True)
class ParserExample:
    """A readable source record, its exact expected segments, and two refusal controls."""

    supported: SourceRecord
    expected: tuple[TextSegment, ...]
    malformed: SourceRecord
    unsupported: SourceRecord


async def check_parser(parser: Parser, context: RequestContext, example: ParserExample) -> None:
    """Check actual parsing, refusal, stable citations and recovery, raising on the first mismatch."""
    if not example.expected or len({s.locator for s in example.expected}) != len(example.expected):
        raise InvalidValue("Supply nonempty, uniquely located parser examples.")
    if example.supported.media_type != example.malformed.media_type:
        raise InvalidValue("The malformed example must exercise a supported media type.")
    if not await parser.supports(context, example.supported.media_type):
        raise InvalidValue("Parser rejected the supported declaration.")
    if await parser.supports(context, example.unsupported.media_type):
        raise InvalidValue("Parser accepted the unsupported declaration.")
    for invalid in (example.unsupported, example.malformed):
        try:
            await parser.parse(context, invalid)
        except InvalidValue:
            pass
        else:
            raise InvalidValue("Parser delivered a record that should be refused.")
        if await parser.parse(context, example.supported) != example.expected:
            raise InvalidValue("Parser returned different text or citations from the example.")
