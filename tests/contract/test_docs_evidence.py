"""A missing optional library, format, or positive observation cannot pass the docs gate."""

import runpy
from pathlib import Path
from xml.etree import ElementTree

import pytest

pytestmark = pytest.mark.contract
CHECK = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools" / "check_docs_run.py"))


@pytest.mark.parametrize("defect", ["missing", "skipped", "failure", "error"])
def test_extra_requires_all_formats_and_zero_skips(tmp_path, defect):
    root = ElementTree.Element("testsuite")
    for name in sorted(CHECK["REQUIRED"]):
        ElementTree.SubElement(root, "testcase", name=name)
    path = tmp_path / "docs.xml"
    doc = ElementTree.ElementTree(root)
    doc.write(path)
    assert CHECK["check"](path) == len(CHECK["REQUIRED"])
    if defect == "missing":
        root.remove(root[-1])
    else:
        ElementTree.SubElement(root[-1], defect)
    doc.write(path)
    with pytest.raises(ValueError):
        CHECK["check"](path)
