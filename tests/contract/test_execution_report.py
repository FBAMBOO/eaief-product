import runpy
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract


def test_execution_report_rejects_missing_sections_and_uncollected_ids():
    checker = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "tools/check_execution_report.py")
    )
    verify = checker["verify"]

    test_id = "tests/unit/example.py::test_synthetic[MIT AND PSF-2.0]"
    template = (
        checker["MANUAL"]
        .read_text(encoding="utf-8")
        .split("## 6. Execution report")[1]
        .split("```")[1]
    )
    sections = [line.split("  ", 1)[0] for line in template.splitlines() if line.startswith("## ")]
    body = "\n".join(sections) + f"\n| A1 | `{test_id}` |"
    verify(body, {test_id}, ["A1"])
    for kind in ("C1", "K1", "T1"):
        verify(body.replace("| A1 |", f"| {kind} |"), {test_id}, [kind])
    for invalid in (
        body.replace("## Not run or not verified", ""),
        body.replace(test_id, test_id + "-absent"),
        body + "\n" + body.splitlines()[-1],
        body.replace("| A1 |", "| A2 |"),
    ):
        with pytest.raises(ValueError):
            verify(invalid, {test_id}, ["A1"])
