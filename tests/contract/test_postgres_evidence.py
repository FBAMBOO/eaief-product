import runpy
from pathlib import Path
from xml.etree import ElementTree

import pytest

pytestmark = pytest.mark.contract
CHECK = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools/check_postgres_run.py"))


def test_postgres_evidence_requires_executed_cases_and_refuses_skips(tmp_path):
    root = ElementTree.Element("testsuite")
    path = tmp_path / "run.xml"
    for name in sorted(CHECK["REQUIRED"]):
        case = ElementTree.SubElement(root, "testcase", name=name)
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(properties, "property", name="storage_backend", value="postgres")
    doc = ElementTree.ElementTree(root)
    doc.write(path)
    assert CHECK["check"](path) == len(CHECK["REQUIRED"])
    omitted = root[-1]
    ElementTree.SubElement(omitted, "skipped")
    doc.write(path)
    with pytest.raises(ValueError, match="unsuccessful cases"):
        CHECK["check"](path)
    root.remove(omitted)
    doc.write(path)
    with pytest.raises(ValueError, match="Missing PostgreSQL"):
        CHECK["check"](path)
