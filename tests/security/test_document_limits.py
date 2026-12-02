"""Budget and namespace checks with inert, deliberately small document fixtures."""

import asyncio

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.kernel.plugins import discover_plugins
from tests.sources.documents import CONTENT, SHEET, WORD, office, pdf
from tests.sources.examples import CASES, CTX, available, record

pytestmark = [pytest.mark.security, pytest.mark.ac("WP05-A4"), pytest.mark.case("parser-limits")]


def parse(name, data, **limits):
    return asyncio.run(
        discover_plugins("eaief.parsers")[name]
        .factory(limits)
        .parse(CTX, record(CASES[name][0], data))
    )


def test_office_counts_unpacked_parts_and_refuses_dtd_but_accepts_clean_package():
    available("docx")
    source = office("docx")
    # Both archives and their expansion are tiny. Move the configured limit across them.
    with pytest.raises(InvalidValue, match="expanded"):
        parse("docx", office("docx", extra_parts={"sample.txt": "abc" * 400}), expanded_bytes=1800)
    assert parse("docx", source, expanded_bytes=1800)[0].text == "Sealed sample"
    bad = office(
        "docx",
        override={
            "word/document.xml": f'<!DOCTYPE document><w:document xmlns:w="{WORD}"><w:body/></w:document>'
        },
    )
    with pytest.raises(InvalidValue):
        parse("docx", bad)
    assert parse("docx", source)[0].locator == "word/document.xml#text:1"


@pytest.mark.parametrize(
    ("name", "changes"),
    [
        ("docx", {"[Content_Types].xml": "<unknown/>"}),
        ("docx", {"word/document.xml": f'<w:document xmlns:w="{WORD}"/>'}),
        (
            "docx",
            {
                "[Content_Types].xml": f'<Types xmlns="{CONTENT}"><a><b><c><d><e><f/></e></d></c></b></a></Types>'
            },
        ),
        (
            "xlsx",
            {
                "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{SHEET}"><sheetData><row><c r="A1" t="s"><v>-1</v></c></row></sheetData></worksheet>'
            },
        ),
        (
            "xlsx",
            {
                "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{SHEET}"><sheetData><row><c r="A1"/><c r="A1"/></row></sheetData></worksheet>'
            },
        ),
        (
            "xlsx",
            {
                "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{SHEET}"><sheetData><row><c r="?"/></row></sheetData></worksheet>'
            },
        ),
    ],
)
def test_office_structure_has_unique_resolvable_locations(name, changes):
    available(name)
    with pytest.raises(InvalidValue):
        parse(name, office(name, override=changes), depth=6)
    assert parse(name, office(name), depth=6)[0].text == "Sealed sample"


def test_pdf_counts_expanded_content_and_accepts_smaller_page():
    available("pdf")
    with pytest.raises(InvalidValue):
        parse("pdf", pdf("sample " * 22, compress=True), expanded_bytes=125)
    assert parse("pdf", pdf("Approved", compress=True), expanded_bytes=125)[0].text == "Approved"


@pytest.mark.parametrize("tag", ["script", "style"])
def test_raw_text_element_with_trailing_slash_hides_content_and_preserves_next_paragraph(tag):
    raw = f"<div><{tag}/>omit this </div> too</{tag}></div><p>Keep this.</p>".encode()
    values = parse("html", raw)
    assert [s.text for s in values] == ["Keep this."]
    _, start, end = values[0].locator.split(":")
    assert raw[int(start) : int(end)] == b"Keep this."


@pytest.mark.parametrize("name", ["pdf", "docx"])
def test_missing_document_library_has_a_public_installation_error_and_core_control(
    monkeypatch, name
):
    from eaief.adapters.parsers import documents
    from eaief.kernel.errors import ConfigurationError

    def missing(_):
        raise ModuleNotFoundError("private installation detail")

    monkeypatch.setattr(documents, "import_module", missing)
    with pytest.raises(ConfigurationError, match="docs extra") as caught:
        parse(name, CASES[name][1])
    assert "private installation detail" not in str(caught.value)
    assert parse("text", b"Ordinary source")[0].text == "Ordinary source"


def test_pdf_checks_direct_structure_depth_outside_the_page_tree():
    available("pdf")
    with pytest.raises(InvalidValue, match="nesting"):
        parse("pdf", pdf(catalog_extra=b"/Synthetic [[[[[1]]]]]"), depth=4)
    assert parse("pdf", pdf(catalog_extra=b"/Synthetic [1]"), depth=4)[0].text == "Sealed sample"


def test_office_references_read_only_attached_parts():
    available("pptx")
    from tests.sources.documents import OFFICE, PACKAGE

    external = f'<Relationship Id="remote" Type="{OFFICE}/image" Target="https://unused.invalid/sample" TargetMode="External"/>'
    valid = f'<Relationship Id="first" Type="{OFFICE}/slide" Target="slides/slide1.xml"/>'

    def source(rels):
        return office(
            "pptx",
            override={
                "ppt/_rels/presentation.xml.rels": f'<Relationships xmlns="{PACKAGE}">{rels}</Relationships>'
            },
        )

    for target in ("../..", "https://unused.invalid/sample"):
        with pytest.raises(InvalidValue):
            parse("pptx", source(valid.replace("slides/slide1.xml", target)))
    with pytest.raises(InvalidValue):
        parse("pptx", source(valid + valid))
    assert parse("pptx", source(valid + external))[0].text == "Sealed sample"
