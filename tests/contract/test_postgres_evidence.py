import argparse
import os
import runpy
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path
from xml.etree import ElementTree

import pytest
import yaml

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "tools/check_postgres_run.py"
CHECK = runpy.run_path(str(CHECKER))
PARTS = ("acceptance-contract", "suites-and-requirements", "other-tests")


def test_postgres_evidence_files_match_matrix_parts() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    postgres = jobs["postgres"]
    parts = [part["name"] for part in postgres["strategy"]["matrix"]["part"]]
    assert len(parts) == len(set(parts)) == 7
    assert "governed-integration" in parts

    steps = postgres["steps"]
    (test_step,) = [step for step in steps if "pytest" in shlex.split(step.get("run", ""))]
    (upload_paths,) = [
        step["with"]["path"]
        for step in steps
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    junit_option = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    junit_option.add_argument("--junitxml", "--junit-xml")
    matrix_name = "${{ matrix.part.name }}"
    expected_reports = []
    expected_coverage = []
    for part in parts:
        args = shlex.split(test_step["run"].replace(matrix_name, part))
        options, _ = junit_option.parse_known_args(args)
        assert options.junitxml == f"postgres-{part}.xml"
        coverage_file = test_step["env"]["COVERAGE_FILE"].replace(matrix_name, part)
        assert coverage_file == f"coverage.{part}"
        uploaded = {path.strip() for path in upload_paths.replace(matrix_name, part).splitlines()}
        assert {options.junitxml, coverage_file} <= uploaded
        expected_reports.append(options.junitxml)
        expected_coverage.append(coverage_file)

    commands = [
        shlex.split(step["run"]) for step in jobs["postgres-evidence"]["steps"] if "run" in step
    ]
    checker = "tools/check_postgres_run.py"
    (check,) = [args for args in commands if checker in args]
    (combine,) = [args for args in commands if ("coverage", "combine") in pairwise(args)]
    assert Counter(check[check.index(checker) + 1 :]) == Counter(expected_reports)
    assert Counter(combine[combine.index("combine") + 1 :]) == Counter(expected_coverage)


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


@pytest.mark.parametrize(
    ("producer_name", "consumer_name", "prefix"),
    [("core-parts", "tests", "core"), ("postgres", "postgres-evidence", "postgres")],
)
def test_failed_test_reports_survive_but_never_pass_evidence(
    tmp_path, producer_name, consumer_name, prefix
):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    producer, consumer = jobs[producer_name], jobs[consumer_name]
    steps = producer["steps"]
    (test,) = [s for s in steps if "pytest" in shlex.split(s.get("run", ""))]
    (upload,) = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert steps.index(test) < steps.index(upload)
    assert "if" not in producer and "if" not in test
    assert consumer["needs"] == producer_name
    delivery = consumer["steps"]
    (download,) = [
        s for s in delivery if s.get("uses", "").startswith("actions/download-artifact@")
    ]
    (check,) = [s for s in delivery if s.get("name") == "Check JUnit delivery and producer status"]
    assert delivery.index(check) == delivery.index(download) + 1
    assert upload["if"] == consumer["if"] == check["if"] == "${{ !cancelled() }}"
    assert all("continue-on-error" not in s for s in (producer, consumer, *steps, *delivery))
    env = check["env"]
    assert env["PRODUCER"] == "${{ needs." + producer_name + ".result }}"
    expected = [f"{prefix}-{part['name']}.xml" for part in producer["strategy"]["matrix"]["part"]]
    assert Counter(env["REPORTS"].split()) == Counter(expected)

    def check_status(upstream, code, message=""):
        result = subprocess.run(
            ["bash", "-e", "-c", check["run"]],
            cwd=tmp_path,
            env={**os.environ, **env, "PRODUCER": upstream},
            timeout=10,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == code, result
        assert message in result.stdout

    # Exercise the actual evidence command with one mutation at a time.
    good = b"<testsuite><testcase name='control'/></testsuite>"
    for name in expected:
        (tmp_path / name).write_bytes(good)
    check_status("success", 0)
    check_status("failure", 1, "upstream test matrix did not succeed")
    sample = tmp_path / expected[-1]
    for tag in ("failure", "error"):
        sample.write_bytes(f"<testsuite><testcase><{tag}/></testcase></testsuite>".encode())
        assert ElementTree.parse(sample).find(f".//{tag}") is not None
        for status in ("failure", "success"):
            check_status(status, 1, f"tests failed, report present: {sample.name}")
        sample.write_bytes(good)
        assert sample.read_bytes() == good
        check_status("success", 0)
    sample.unlink()
    assert not sample.exists()
    for status in ("failure", "success"):
        check_status(status, 1, f"report missing: {sample.name}")
    sample.write_bytes(good)
    assert all((tmp_path / name).read_bytes() == good for name in expected)
    check_status("success", 0)
