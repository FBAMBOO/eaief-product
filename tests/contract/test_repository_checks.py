import io
import json
import runpy
from pathlib import Path
from zipfile import ZipFile

import pytest

pytestmark = pytest.mark.contract
TOOLS = Path(__file__).resolve().parents[2] / "tools"


@pytest.mark.parametrize(
    "unexpected",
    ["legacy/source.py", "eaief/docs/guide.md", "tests/test_cli.py", "other/__init__.py"],
)
def test_wheel_check_accepts_package_and_rejects_foreign_members(tmp_path, unexpected):
    check = runpy.run_path(str(TOOLS / "check_wheel.py"))["check_wheel"]
    wheel = tmp_path / "eaief-1-py3-none-any.whl"
    entries = (
        "eaief/__init__.py",
        "eaief/kernel/__init__.py",
        "eaief/model/data/payloads.json",
        "eaief/model/data/source_document.json",
        "eaief/model/data/catalogue_payloads.json",
        "eaief/ports/testing/__init__.py",
        "eaief/adapters/storage/migrations/env.py",
        "eaief/adapters/storage/migrations/versions/initial.py",
        "eaief/adapters/storage/migrations/versions/policy_identity.py",
        "eaief/services/policy/default.yaml",
        "eaief/adapters/policy/decision.rego",
        "eaief/py.typed",
        "eaief-1.dist-info/entry_points.txt",
        "eaief-1.dist-info/METADATA",
    )
    with ZipFile(wheel, "w") as archive:
        for entry in entries:
            archive.writestr(entry, "")
    assert check(wheel) == len(entries)
    with ZipFile(wheel, "a") as archive:
        archive.writestr(unexpected, "")
    with pytest.raises(ValueError, match="Unexpected"):
        check(wheel)
    with ZipFile(wheel, "w") as archive:
        archive.writestr(entries[0], "")
    with pytest.raises(ValueError, match="Missing"):
        check(wheel)


def test_archive_comparison_rejects_changed_deleted_extra_files():
    compare = runpy.run_path(str(TOOLS / "check_freeze.py"))["compare"]
    expected = {"original": b"mode and blob", "still present": b"same", "missing": b"gone"}
    assert compare("source", expected, expected.copy()) == []
    changed = {"original": b"other", "still present": b"same", "extra": b"new"}
    errors = compare("source", expected, changed)
    assert [line.rsplit(": ", 1)[-1] for line in errors] == ["extra", "missing", "original"]


def test_licence_policy_requires_review_for_unapproved_expressions():
    permitted = runpy.run_path(str(TOOLS / "review_dependencies.py"))["permitted"]
    for valid in ("MIT", "BSD-3-Clause", "Apache-2.0 OR BSD-2-Clause", "ISC", "PSF-2.0"):
        assert permitted(valid)
    for invalid in ("MPL-2.0", "Unclassified", "MIT AND MPL-2.0", "LicenceRef-Custom"):
        assert not permitted(invalid)


def test_dependency_review_only_queries_the_public_registry(monkeypatch):
    review = runpy.run_path(str(TOOLS / "review_dependencies.py"))["release"]
    requested = []

    def public_metadata(url, timeout):
        requested.append(url)
        return io.BytesIO(
            json.dumps(
                {
                    "info": {"license_expression": "MIT"},
                    "vulnerabilities": [{"id": "example-advisory"}],
                }
            ).encode()
        )

    monkeypatch.setitem(review.__globals__, "urlopen", public_metadata)
    candidate = {"name": "sample", "version": "1.0"}
    for source in ({"path": "local"}, {"registry": "https://example.invalid/simple"}):
        assert review({**candidate, "source": source}) == ("sample", "1.0", "Unreviewed source", [])
    assert requested == []
    assert review({**candidate, "source": {"registry": "https://pypi.org/simple"}}) == (
        "sample",
        "1.0",
        "MIT",
        ["example-advisory"],
    )
    assert requested == ["https://pypi.org/pypi/sample/1.0/json"]


def test_sortedcontainers_review_is_release_specific(monkeypatch):
    review = runpy.run_path(str(TOOLS / "review_dependencies.py"))["release"]
    monkeypatch.setitem(
        review.__globals__,
        "urlopen",
        lambda url, timeout: io.BytesIO(b'{"info": {"license": "Apache 2.0"}}'),
    )
    scoped = {"name": "sortedcontainers", "source": {"registry": "https://pypi.org/simple"}}
    assert review({**scoped, "version": "2.4.0"})[2] == "Apache-2.0"
    unknown = review({**scoped, "version": "0.0.0"})[2]
    assert not review.__globals__["permitted"](unknown)


@pytest.mark.parametrize(
    ("lines", "expected"), [({1}, pytest.ExitCode.TESTS_FAILED), ({1, 2, 3}, 0)]
)
def test_model_coverage_gate_withholds_below_floor_and_accepts_control(
    tmp_path, monkeypatch, lines, expected
):
    from types import SimpleNamespace

    from coverage import CoverageData

    module = tmp_path / "eaief" / "model" / "sample.py"
    module.parent.mkdir(parents=True)
    module.write_text("one = 1\ntwo = 2\nthree = 3\n", encoding="utf-8")
    path = tmp_path / ".coverage"
    data = CoverageData(basename=str(path))
    data.add_lines({str(module): lines})
    data.write()
    rcfile = tmp_path / "coverage.ini"
    rcfile.write_text("[report]\nprecision = 2\n", encoding="utf-8")
    monkeypatch.setenv("COVERAGE_FILE", str(path))
    monkeypatch.setenv("COVERAGE_RCFILE", str(rcfile))
    options = {"no_cov": False, "cov_source": ["eaief"], "cov_fail_under": 85}
    session = SimpleNamespace(
        exitstatus=0,
        config=SimpleNamespace(
            getoption=options.get, pluginmanager=SimpleNamespace(getplugin=lambda name: None)
        ),
    )
    finish = runpy.run_path(str(TOOLS.parent / "tests" / "conftest.py"))["pytest_sessionfinish"]
    finish(session, 0)
    assert session.exitstatus == expected


def test_only_controller_checks_model_coverage_after_both_workers_save(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from coverage import Coverage, CoverageData

    module = tmp_path / "eaief" / "model" / "sample.py"
    module.parent.mkdir(parents=True)
    module.write_text("one = 1\ntwo = 2\nthree = 3\n", encoding="utf-8")
    path = tmp_path / ".coverage"
    rcfile = tmp_path / "coverage.ini"
    rcfile.write_text("[report]\nprecision = 2\n", encoding="utf-8")
    monkeypatch.setenv("COVERAGE_FILE", str(path))
    monkeypatch.setenv("COVERAGE_RCFILE", str(rcfile))

    active = CoverageData(basename=str(path), suffix=True)
    active.add_lines({str(module): {1}})
    finished = CoverageData(basename=str(path), suffix=True)
    finished.add_lines({str(module): {2, 3}})
    finished.write()

    options = {"no_cov": False, "cov_source": ["eaief"], "cov_fail_under": 85}
    config = {"getoption": options.get, "pluginmanager": SimpleNamespace(getplugin=lambda _: None)}
    worker = SimpleNamespace(
        exitstatus=0, config=SimpleNamespace(**config, workerinput={"workerid": "gw1"})
    )
    controller = SimpleNamespace(exitstatus=0, config=SimpleNamespace(**config))
    finish = runpy.run_path(str(TOOLS.parent / "tests" / "conftest.py"))["pytest_sessionfinish"]
    finish(worker, 0)
    active.write()
    assert worker.exitstatus == 0 and not path.exists()

    # The controller receives both finished data files, just as pytest-cov does after xdist shuts down.
    combined = Coverage(data_file=str(path), config_file=str(rcfile))
    combined.combine(strict=True)
    combined.save()
    finish(controller, 0)
    assert controller.exitstatus == 0
    assert sorted(combined.get_data().lines(str(module))) == [1, 2, 3]
