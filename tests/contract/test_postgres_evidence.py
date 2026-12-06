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


@pytest.mark.parametrize("second_report", ["passed", "omitted", "skipped", "failure", "error"])
def test_postgres_evidence_checks_two_reports(tmp_path: Path, second_report: str) -> None:
    names = sorted(CHECK["REQUIRED"])
    split = len(names) // 2
    first = tmp_path / "postgres-acceptance-contract.xml"
    second = tmp_path / "postgres-remaining.xml"
    ElementTree.ElementTree(_postgres_suite(names[:split])).write(first)
    suite = _postgres_suite(names[split:])
    if second_report in {"skipped", "failure", "error"}:
        ElementTree.SubElement(suite[0], second_report)
    ElementTree.ElementTree(suite).write(second)

    reports = [first] if second_report == "omitted" else [first, second]
    result = subprocess.run(
        [sys.executable, CHECKER, *reports], capture_output=True, encoding="utf-8", check=False
    )
    if second_report == "passed":
        assert result.returncode == 0, result.stderr
        assert f"{len(names)} PostgreSQL tests executed successfully" in result.stdout
        return

    assert result.returncode == 1, result.stdout
    if second_report == "omitted":
        assert f"Missing PostgreSQL cases {names[split:]}" in result.stderr
    else:
        assert f"unsuccessful cases [{names[split]!r}]" in result.stderr
