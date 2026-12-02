"""Installed parser factories for the eaief.parsers group."""

from collections.abc import Mapping
from importlib.metadata import version

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest

from .core import MEDIA, DocumentParser, ParseLimits


class _Options(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    raw_bytes: int = Field(default=ParseLimits.raw_bytes, gt=0)
    expanded_bytes: int = Field(default=ParseLimits.expanded_bytes, gt=0)
    depth: int = Field(default=ParseLimits.depth, gt=0)
    segments: int = Field(default=ParseLimits.segments, gt=0)


class _CSVOptions(_Options):
    delimiter: str = Field(default=",", pattern=r"^[,;\t|]$")


class ParserFactory:
    """Publish a parser's media types and validate configuration at construction."""

    def __init__(self, name: str) -> None:
        self.options = _CSVOptions if name == "csv" else _Options
        self.manifest = PluginManifest(
            name=name,
            version=version("eaief"),
            port="Parser",
            capabilities=tuple(sorted(MEDIA[name])),
            configuration_schema=self.options.model_json_schema(),
        )

    def __call__(self, config: Mapping[str, JsonValue]) -> DocumentParser:
        try:
            opts = self.options.model_validate(dict(config))
        except ValidationError:
            raise ConfigurationError("Invalid parser limits or dialect.") from None
        limits = ParseLimits(opts.raw_bytes, opts.expanded_bytes, opts.depth, opts.segments)
        return DocumentParser(
            self.manifest.name,
            limits,
            delimiter=opts.delimiter if isinstance(opts, _CSVOptions) else ",",
        )


text = ParserFactory("text")
markdown = ParserFactory("markdown")
html = ParserFactory("html")
csv = ParserFactory("csv")
json = ParserFactory("json")
jsonl = ParserFactory("jsonl")
pdf = ParserFactory("pdf")
docx = ParserFactory("docx")
xlsx = ParserFactory("xlsx")
pptx = ParserFactory("pptx")
