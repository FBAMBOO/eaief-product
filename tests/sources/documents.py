"""Small self-contained binary fixtures written without importing an extraction library."""

import io
import zipfile
import zlib
from xml.sax.saxutils import escape

OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
SLIDE = "http://schemas.openxmlformats.org/presentationml/2006/main"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"


def pdf(text="Sealed sample", compress=False, *, catalog_extra=b""):
    content = f"BT /F1 12 Tf 10 20 Td ({text}) Tj ET".encode("ascii")
    if compress:
        stream = zlib.compress(content)
        encoding = b" /Filter /FlateDecode"
    else:
        stream, encoding = content, b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(stream)).encode()
        + encoding
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(data)
    data.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return bytes(data)


def office(family, value="Sealed sample", *, extra_parts=None, override=None):
    value = escape(value)
    main = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}[
        family
    ]

    def relations(entries):
        items = "".join(
            f'<Relationship Id="{i}" Target="{target}" Type="{OFFICE}/{kind}"/>'
            for i, target, kind in entries
        )
        return f'<Relationships xmlns="{PACKAGE}">{items}</Relationships>'

    families = {
        "docx": "wordprocessingml.document",
        "xlsx": "spreadsheetml.sheet",
        "pptx": "presentationml.presentation",
    }
    parts = {
        "[Content_Types].xml": f'<Types xmlns="{CONTENT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/{main}" ContentType="application/vnd.openxmlformats-officedocument.{families[family]}.main+xml"/></Types>',
        "_rels/.rels": relations([("main", main, "officeDocument")]),
    }
    if family == "docx":
        parts[main] = (
            f'<w:document xmlns:w="{WORD}"><w:body><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:body></w:document>'
        )
    elif family == "pptx":
        parts[main] = (
            f'<p:presentation xmlns:p="{SLIDE}" xmlns:r="{OFFICE}"><p:sldIdLst><p:sldId id="256" r:id="first"/></p:sldIdLst></p:presentation>'
        )
        parts["ppt/_rels/presentation.xml.rels"] = relations(
            [("first", "slides/slide1.xml", "slide")]
        )
        parts["ppt/slides/slide1.xml"] = (
            f'<p:sld xmlns:p="{SLIDE}" xmlns:a="{DRAW}"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{value}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
        )
    else:
        parts[main] = (
            f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE}"><sheets><sheet name="Readings" sheetId="1" r:id="first"/></sheets></workbook>'
        )
        parts["xl/_rels/workbook.xml.rels"] = relations(
            [
                ("first", "worksheets/sheet1.xml", "worksheet"),
                ("strings", "sharedStrings.xml", "sharedStrings"),
            ]
        )
        parts["xl/sharedStrings.xml"] = f'<sst xmlns="{SHEET}"><si><t>{value}</t></si></sst>'
        parts["xl/worksheets/sheet1.xml"] = (
            f'<worksheet xmlns="{SHEET}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>'
        )
    parts.update(extra_parts or {})
    parts.update(override or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, contents in parts.items():
            archive.writestr(name, contents)
    return buffer.getvalue()


def cited_text(data, locator):
    """Read the citation from one of these generated document fixtures independently."""
    import re
    from xml.etree.ElementTree import fromstring

    if locator.startswith("page:"):
        pages = re.findall(rb"\bstream\n(.*?)\nendstream\b", data, re.DOTALL)
        stream = pages[int(locator.removeprefix("page:")) - 1]
        if b"/FlateDecode" in data:
            stream = zlib.decompress(stream)
        return re.search(rb"\(([^()]*)\) Tj", stream)[1].decode("ascii")
    part, anchor = locator.split("#")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = fromstring(archive.read(part))
        kind, index = anchor.split(":")
        if kind == "text":
            return [
                node.text for node in root.iter() if node.tag in {f"{{{WORD}}}t", f"{{{DRAW}}}t"}
            ][int(index) - 1]
        cell = root.find(f".//{{{SHEET}}}c[@r='{index}']")
        if cell.find(f"{{{SHEET}}}f") is not None:
            return "=" + cell.findtext(f"{{{SHEET}}}f")
        shared = fromstring(archive.read("xl/sharedStrings.xml"))
        entry = shared.findall(f"{{{SHEET}}}si")[int(cell.findtext(f"{{{SHEET}}}v"))]
        return "".join(entry.itertext())
