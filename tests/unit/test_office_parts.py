"""Document projection independently of optional XML decoding, using trusted synthetic trees."""

import io
import zipfile
from xml.etree.ElementTree import fromstring

import pytest

from eaief.adapters.parsers.core import ParseLimits
from eaief.adapters.parsers.documents import _check_pdf_nesting, _OfficePackage
from eaief.kernel.errors import InvalidValue
from tests.sources.documents import DRAW, OFFICE, PACKAGE, SHEET, SLIDE, WORD, office

pytestmark = pytest.mark.unit


@pytest.fixture
def projection(monkeypatch):
    """Supply already-parsed parts so these cases exercise package selection in core."""

    def build(family, **changes):
        raw = office(family, **changes)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            trees = {part: fromstring(archive.read(part)) for part in archive.namelist()}
            monkeypatch.setattr(_OfficePackage, "xml", lambda self, name: trees[name])
            return _OfficePackage(archive, ParseLimits())

    return build


def test_word_projection_uses_only_body_runs(projection):
    document = f'<w:document xmlns:w="{WORD}"><w:background><w:t>Background</w:t></w:background><w:body><w:p><w:r><w:t>First</w:t><w:t>Second</w:t></w:r></w:p></w:body></w:document>'
    assert list(projection("docx", override={"word/document.xml": document}).text("docx")) == [
        ("word/document.xml#text:1", "First"),
        ("word/document.xml#text:2", "Second"),
    ]
    with pytest.raises(InvalidValue, match="body"):
        list(
            projection(
                "docx", override={"word/document.xml": f'<w:document xmlns:w="{WORD}"/>'}
            ).text("docx")
        )


def test_slide_selection_follows_order_and_omits_orphans(projection):
    def slide(label):
        return f'<p:sld xmlns:p="{SLIDE}" xmlns:a="{DRAW}"><a:t>{label}</a:t></p:sld>'

    def link(identifier, target):
        return f'<Relationship Id="{identifier}" Type="{OFFICE}/slide" Target="{target}"/>'

    external = f'<Relationship Id="external" Type="{OFFICE}/image" TargetMode="External" Target="https://unused.invalid/fixture"/>'

    def rels(body):
        return f'<Relationships xmlns="{PACKAGE}">{body}</Relationships>'

    main = f'<p:presentation xmlns:p="{SLIDE}" xmlns:r="{OFFICE}"><p:sldIdLst><p:sldId r:id="two"/><p:sldId r:id="one"/></p:sldIdLst></p:presentation>'
    original = link("one", "slides/slide1.xml") + link("two", "slides/slide2.xml")
    key = "ppt/_rels/presentation.xml.rels"
    parts = {
        "ppt/presentation.xml": main,
        key: rels(original + external),
        "ppt/slides/slide1.xml": slide("Second"),
        "ppt/slides/slide2.xml": slide("First"),
        "ppt/slides/slide3.xml": slide("Unreferenced"),
    }
    assert list(projection("pptx", override=parts).text("pptx")) == [
        ("ppt/slides/slide2.xml#text:1", "First"),
        ("ppt/slides/slide1.xml#text:1", "Second"),
    ]
    for invalid in (
        link("two", "slides/slide3.xml"),
        link("bad", "../../../outside"),
        link("remote", "https://unused.invalid/fixture"),
    ):
        with pytest.raises(InvalidValue, match="relationship"):
            list(projection("pptx", override=parts | {key: rels(original + invalid)}).text("pptx"))
    with pytest.raises(InvalidValue, match="slide"):
        list(
            projection("pptx", override=parts | {"ppt/slides/slide2.xml": "<other/>"}).text("pptx")
        )


def test_cells_preserve_literals_and_resolve_declared_shared_strings(projection):
    path = "xl/worksheets/sheet1.xml"

    def sheet(cells):
        return f'<worksheet xmlns="{SHEET}"><sheetData><row>{cells}</row></sheetData></worksheet>'

    source = sheet(
        '<c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>Port</t><t>able</t></is></c><c r="C1"><f>1+1</f><v>99</v></c><c r="D1"><v>1.20</v></c>'
    )
    assert list(projection("xlsx", override={path: source}).text("xlsx")) == [
        (path + "#cell:A1", "Sealed sample"),
        (path + "#cell:B1", "Portable"),
        (path + "#cell:C1", "=1+1"),
        (path + "#cell:D1", "1.20"),
    ]
    for bad in ('<c r="1A"/>', '<c r="A1" t="s"><v>-1</v></c>'):
        with pytest.raises(InvalidValue):
            list(projection("xlsx", override={path: sheet(bad)}).text("xlsx"))
    with pytest.raises(InvalidValue, match="sheet"):
        list(projection("xlsx", override={path: "<other/>"}).text("xlsx"))


def test_depth_of_direct_document_objects_counts_containers_and_ends_at_leaves():
    data = {"label": [1, 2, {"units": "samples"}]}
    _check_pdf_nesting(data, 3)
    with pytest.raises(InvalidValue, match="nesting"):
        _check_pdf_nesting(data, 2)
