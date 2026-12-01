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
