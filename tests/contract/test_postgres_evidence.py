import runpy
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from xml.etree import ElementTree

import pytest

pytestmark = pytest.mark.contract
CHECKER = Path(__file__).resolve().parents[2] / "tools/check_postgres_run.py"
CHECK = runpy.run_path(str(CHECKER))
PARTS = ("acceptance-contract", "suites-and-requirements", "other-tests")


def _postgres_suite(names: Iterable[str]) -> ElementTree.Element:
    root = ElementTree.Element("testsuite")
    for name in names:
        case = ElementTree.SubElement(root, "testcase", name=name)
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(properties, "property", name="storage_backend", value="postgres")
    return root


def test_postgres_evidence_requires_executed_cases_and_refuses_skips(tmp_path):
    root = _postgres_suite(sorted(CHECK["REQUIRED"]))
    path = tmp_path / "run.xml"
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


def test_postgres_evidence_refuses_one_missing_grant_parameter(tmp_path):
    path = tmp_path / "grants.xml"
    grant = "test_tenant_function_requires_its_grant"
    absent = f"{grant}[asyncio-eaief_current_tenant()]"
    kept = f"{grant}[asyncio-eaief_bind_tenant(text)]"
    assert {absent, kept} <= CHECK["REQUIRED"]
    root = _postgres_suite(CHECK["REQUIRED"] - {absent})
    ElementTree.ElementTree(root).write(path)
    with pytest.raises(ValueError) as refused:
        CHECK["check"](path)
    assert absent in str(refused.value) and kept not in str(refused.value)


@pytest.fixture
def reports(tmp_path: Path) -> list[Path]:
    names = sorted(CHECK["REQUIRED"])
    paths = []
    for index, part in enumerate(PARTS):
        path = tmp_path / f"postgres-{part}.xml"
        ElementTree.ElementTree(_postgres_suite(names[index :: len(PARTS)])).write(path)
        paths.append(path)
    return paths


def _check_reports(reports: list[Path]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, CHECKER, *reports], capture_output=True, encoding="utf-8", check=False
    )


def test_postgres_evidence_checks_three_reports(reports: list[Path]) -> None:
    result = _check_reports(reports)
    assert result.returncode == 0, result.stderr
    assert f"{len(CHECK['REQUIRED'])} PostgreSQL tests executed successfully" in result.stdout


@pytest.mark.parametrize("index", range(len(PARTS)), ids=PARTS)
@pytest.mark.parametrize("problem", ["omitted", "missing-file", "skipped", "failure", "error"])
def test_postgres_evidence_refuses_bad_report(
    reports: list[Path], index: int, problem: str
) -> None:
    path = reports[index]
    suite = ElementTree.parse(path)
    names = [case.attrib["name"] for case in suite.iter("testcase")]
    if problem == "omitted":
        reports.pop(index)
        expected = f"ValueError: Missing PostgreSQL cases {names}, unsuccessful cases []"
    elif problem == "missing-file":
        path.unlink()
        expected = f"FileNotFoundError: [Errno 2] No such file or directory: {str(path)!r}"
    else:
        ElementTree.SubElement(suite.getroot()[0], problem)
        suite.write(path)
        expected = f"ValueError: Missing PostgreSQL cases [], unsuccessful cases [{names[0]!r}]"

    result = _check_reports(reports)
    assert result.returncode == 1, result.stdout
    assert result.stderr.splitlines()[-1] == expected
