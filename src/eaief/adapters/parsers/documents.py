"""Optional, local-only PDF and Office Open XML text extraction."""

import io
import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterator
from importlib import import_module
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, ParseError

from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.source_errors import DocumentLimit

from .core import ParseLimits, Segment

_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_SLIDE = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _xml(data: bytes, limits: ParseLimits) -> Element:
    parser = import_module("defusedxml.ElementTree")
    events = parser.iterparse(io.BytesIO(data), events=("start", "end"), forbid_dtd=True)
    depth = 0
    for event, _ in events:
        depth += 1 if event == "start" else -1
        if depth > limits.depth:
            raise DocumentLimit("nesting")
    root: Element = events.root
    return root


class _OfficePackage:
    def __init__(self, archive: zipfile.ZipFile, limits: ParseLimits) -> None:
        self.parts: dict[str, bytes] = {}
        remaining = limits.expanded_bytes
        for member in archive.infolist():
            if member.is_dir():
                continue
            if member.filename in self.parts:
                raise InvalidValue("Ambiguous office package part.")
            if member.file_size > remaining:
                raise DocumentLimit("expanded_size")
            if member.flag_bits & 1:
                raise InvalidValue("Encrypted office package parts are unsupported.")
            codec_error: type[Exception] = zlib.error
            if member.compress_type == zipfile.ZIP_LZMA:
                codec_error = import_module("lzma").LZMAError
            elif member.compress_type == getattr(zipfile, "ZIP_ZSTANDARD", None):
                codec_error = import_module("compression.zstd").ZstdError
            with archive.open(member) as stream:
                try:
                    data = stream.read(min(member.file_size, remaining) + 1)
                except codec_error:
                    raise InvalidValue("Malformed compressed office package part.") from None
                except OSError as error:
                    # libbz2 reports invalid in-memory input as a bare OSError.
                    if (
                        member.compress_type != zipfile.ZIP_BZIP2
                        or type(error) is not OSError
                        or error.errno is not None
                    ):
                        raise
                    raise InvalidValue("Invalid bzip2 office package part.") from None
            if len(data) != member.file_size or len(data) > remaining:
                raise InvalidValue("Invalid office package size.")
            remaining -= len(data)
            self.parts[member.filename] = data
        self.limits = limits
        content_types = self.xml("[Content_Types].xml")
        if (
            content_types.tag
            != "{http://schemas.openxmlformats.org/package/2006/content-types}Types"
        ):
            raise InvalidValue("Invalid package content types.")

    def xml(self, name: str) -> Element:
        return _xml(self.parts[name], self.limits)

    def relations(self, owner: str) -> dict[str, tuple[str, str]]:
        """Read only internal package relationships without extracting or opening a path."""
        directory, filename = posixpath.split(owner)
        path = posixpath.join(directory, "_rels", filename + ".rels")
        result = {}
        for relation in self.xml(path).findall(_PACKAGE + "Relationship"):
            if relation.get("TargetMode", "Internal") != "Internal":
                continue
            target = relation.attrib["Target"]
            url = urlsplit(target)
            if url.netloc or url.scheme or url.query or url.fragment or "\\" in target:
                raise InvalidValue("Unsupported office relationship.")
            part = posixpath.normpath(posixpath.join(directory, url.path)).lstrip("/")
            identifier = relation.attrib["Id"]
            if part.startswith("../") or identifier in result:
                raise InvalidValue("Invalid office relationship.")
            result[identifier] = relation.attrib["Type"], part
        return result

    def text(self, family: str) -> Iterator[Segment]:
        (main,) = [
            p for kind, p in self.relations("").values() if kind == _OFFICE + "/officeDocument"
        ]
        document = self.xml(main)
        if family == "docx" and document.tag == _WORD + "document":
            body = document.find(_WORD + "body")
            if body is None:
                raise InvalidValue("Missing document body.")
            for index, node in enumerate(body.iter(_WORD + "t"), 1):
                yield f"{main}#text:{index}", node.text or ""
            return
        relations = self.relations(main)
        if family == "pptx" and document.tag == _SLIDE + "presentation":
            for slide in document.findall(f"{_SLIDE}sldIdLst/{_SLIDE}sldId"):
                kind, part = relations[slide.attrib[f"{{{_OFFICE}}}id"]]
                root = self.xml(part)
                if kind != _OFFICE + "/slide" or root.tag != _SLIDE + "sld":
                    raise InvalidValue("Invalid slide reference.")
                for index, node in enumerate(root.iter(_DRAW + "t"), 1):
                    yield f"{part}#text:{index}", node.text or ""
            return
        if family != "xlsx" or document.tag != _SHEET + "workbook":
            raise InvalidValue("Office document does not match its media type.")
        shared = []
        for kind, path in relations.values():
            if kind == _OFFICE + "/sharedStrings":
                for item in self.xml(path).findall(_SHEET + "si"):
                    shared.append("".join(n.text or "" for n in item.iter(_SHEET + "t")))
        for sheet in document.findall(f"{_SHEET}sheets/{_SHEET}sheet"):
            kind, part = relations[sheet.attrib[f"{{{_OFFICE}}}id"]]
            root = self.xml(part)
            if kind != _OFFICE + "/worksheet" or root.tag != _SHEET + "worksheet":
                raise InvalidValue("Invalid sheet reference.")
            for cell in root.findall(f"{_SHEET}sheetData/{_SHEET}row/{_SHEET}c"):
                address = cell.attrib["r"]
                if not re.fullmatch("[A-Z]+[1-9][0-9]*", address):
                    raise InvalidValue("Invalid cell reference.")
                formula = cell.find(_SHEET + "f")
                text = cell.findtext(_SHEET + "v", "")
                if formula is not None:
                    text = "=" + (formula.text or "")
                elif cell.get("t") == "s":
                    if not text.isascii() or not text.isdecimal():
                        raise InvalidValue("Invalid shared string index.")
                    text = shared[int(text)]
                elif cell.get("t") == "inlineStr":
                    text = "".join(n.text or "" for n in cell.iter(_SHEET + "t"))
                yield f"{part}#cell:{address}", text


def _check_pdf_nesting(obj: object, limit: int) -> None:
    # Indirect references are leaves here. The xref traversal inspects each target
    # once, so a page pointing back to its parent is not an infinite container.
    pending: list[tuple[object, int]] = [(obj, 1)]
    while pending:
        node, depth = pending.pop()
        if isinstance(node, (dict, list)):
            if depth > limit:
                raise DocumentLimit("nesting")
            children = node.values() if isinstance(node, dict) else node
            pending.extend((child, depth + 1) for child in children)


def _pdf(raw: bytes, limits: ParseLimits) -> Iterator[Segment]:
    pdf = import_module("pypdf")
    generic = import_module("pypdf.generic")
    cap = limits.expanded_bytes
    with pdf.apply_configuration(
        jbig2dec_binary=None,
        disable_legacy_handling=True,
        maximum_declared_stream_length=cap,
        array_based_stream_maximum_output_length=cap,
        stream_decoding_work_maximum_length=cap,
        zlib_maximum_output_length=cap,
        zlib_maximum_recovery_input_length=0,
        lzw_maximum_output_length=cap,
        run_length_maximum_output_length=cap,
        brotli_maximum_output_length=cap,
        image_maximum_buffer_size=cap,
        jbig2_maximum_output_length=cap,
        flate_maximum_columns=cap,
        flate_maximum_row_length=cap,
        array_maximum_element_count=cap,
        dictionary_maximum_element_count=cap,
        page_tree_maximum_depth=limits.depth,
        page_tree_maximum_entries=limits.segments,
        stream_filters_maximum_length=1,
        stream_parsing_work_maximum_count=cap,
        xform_maximum_invocations_per_extraction=limits.segments,
    ):
        try:
            reader = pdf.PdfReader(io.BytesIO(raw), strict=True)
            if reader.is_encrypted:
                raise InvalidValue("Encrypted PDF documents are unsupported.")
            # Inspect every cross-referenced stream before extracting any page. Only the
            # byte-preserving and Flate filters are supported in this text extraction profile.
            remaining = cap
            for generation, entries in reader.xref.items():
                for number in entries:
                    if number == 0 or reader.xref_free_entry.get(generation, {}).get(number):
                        continue
                    obj = reader.get_object(generic.IndirectObject(number, generation, reader))
                    _check_pdf_nesting(obj, limits.depth)
                    if isinstance(obj, generic.StreamObject):
                        if obj.get("/Filter") not in (None, "/FlateDecode") or "/F" in obj:
                            raise InvalidValue("Unsupported PDF stream filter or external stream.")
                        remaining -= len(obj.get_data())
                        if remaining < 0:
                            raise DocumentLimit("expanded_size")
            for number in reader.xref_objStm:
                _check_pdf_nesting(reader.get_object(number), limits.depth)
            for index, page in enumerate(reader.pages, 1):
                yield f"page:{index}", page.extract_text()
        except pdf.errors.PyPdfError:
            raise InvalidValue("Malformed or unsupported PDF document.") from None


def binary_segments(family: str, raw: bytes, limits: ParseLimits) -> Iterator[Segment]:
    """Read a binary document in memory or refuse malformed, excessive or unavailable input."""
    try:
        if family == "pdf":
            yield from _pdf(raw, limits)
        else:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                yield from _OfficePackage(archive, limits).text(family)
    except ModuleNotFoundError:
        raise ConfigurationError(
            "Install the docs extra to parse PDF and Office documents."
        ) from None
    except (
        zipfile.BadZipFile,
        EOFError,
        LookupError,
        ValueError,
        ParseError,
        zlib.error,
        NotImplementedError,
    ):
        raise InvalidValue("Malformed or unsupported binary document.") from None
