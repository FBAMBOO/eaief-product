"""Run intentional regressions in separate short processes and verify their exact failures."""

import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

PREFIX = [
    sys.executable,
    "-m",
    "pytest",
    "-o",
    "addopts=",
    "--import-mode=importlib",
    "--no-cov",
    "-q",
    "-s",
    "--tb=short",
    "-k",
    "asyncio and sqlite",
]


def main():
    folder = Path(os.environ["ISSUE21_OUTPUT"]) / "controls"
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [*PREFIX, "tests/issue21_controls.py::test_single_permit_receipt"], check=True, timeout=60
    )
    selections = {
        "drop": (
            "tests/integration/test_policy_enforcement.py::test_concurrent_enforcement_produces_one_record_per_call",
            "12 == (1 + 12)",
        ),
        "serial": (
            "tests/resilience/test_policy_decision_window.py::test_six_slow_decisions_overlap_and_load_revision_once",
            "1 == 6",
        ),
    }
    for mode, (node, message) in selections.items():
        output = folder / mode
        xml = folder / (mode + ".xml")
        result = subprocess.run(
            [
                *PREFIX,
                "-p",
                "tests.issue21_controls",
                "-p",
                "tests.issue21_probe",
                f"--junitxml={xml}",
                node,
            ],
            env=os.environ
            | {"ISSUE21_REPETITIONS": "1", "ISSUE21_CONTROL": mode, "ISSUE21_OUTPUT": str(output)},
            timeout=60,
        )
        failures = ElementTree.parse(xml).findall(".//failure")
        assert (
            result.returncode == 1
            and len(failures) == 1
            and message in failures[0].get("message", "")
        ), mode
        summary = json.loads((output / "summary.jsonl").read_text(encoding="utf-8"))["summary"]
        assert summary["status"] == "failed" and summary["unrecorded_permits"] == 0, mode
        if mode == "drop":
            assert summary["calls"] == 12 and len(summary["unrecorded_calls"]) == 1
        else:
            properties = summary["properties"]
            assert (
                properties["peak_evaluations"],
                properties["loads"],
                properties["raw_permits"],
                properties["delivered_permits"],
            ) == (1, 1, 6, 6)
        print(f"Verified expected {mode} failure: {message}", flush=True)


if __name__ == "__main__":
    main()
