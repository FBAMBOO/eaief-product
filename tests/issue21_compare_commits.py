"""Run the identical slow-commit schedule on the original and corrected tests, one process per item."""

import json
import os
import subprocess
import sys
from pathlib import Path

BASELINE, FIXED = sys.argv[1:]
OUTPUT = Path(os.environ["ISSUE21_OUTPUT"]).resolve() / "controlled"
SCHEDULES = {
    "twelve": (
        "tests/integration/test_policy_enforcement.py::test_concurrent_enforcement_produces_one_record_per_call",
        "0.52",
    ),
    "six": (
        "tests/resilience/test_policy_decision_window.py::test_six_slow_decisions_overlap_and_load_revision_once",
        "0.27",
    ),
}


def main():
    for phase, checkout in (("original", BASELINE), ("corrected", FIXED)):
        root = Path(checkout).resolve()
        for case, (node, delay) in SCHEDULES.items():
            output = OUTPUT / (phase + "-" + case)
            args = [
                sys.executable,
                "-m",
                "pytest",
                "-o",
                "addopts=",
                "--strict-config",
                "--strict-markers",
                "--import-mode=importlib",
                "--cov=eaief",
                "--cov-report=",
                "-q",
                "-s",
                "--tb=short",
                "-p",
                "issue21_delay",
                "-p",
                "tests.issue21_probe",
                node,
                "-k",
                "asyncio and sqlite",
            ]
            env = os.environ | {
                "PYTHONPATH": os.pathsep.join(
                    [str(root / "src"), str(Path(__file__).resolve().parent)]
                ),
                "ISSUE21_REPETITIONS": "1",
                "ISSUE21_COMMIT_DELAY": delay,
                "ISSUE21_OUTPUT": str(output),
                "GITHUB_SHA": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=root, text=True
                ).strip(),
            }
            try:
                code = subprocess.run(args, cwd=root, env=env, timeout=50).returncode
            except subprocess.TimeoutExpired:
                # The probe persists the decision and chain evidence before fixture/driver teardown.
                code = "timeout"
            report = json.loads((output / "summary.jsonl").read_text(encoding="utf-8"))["summary"]
            assert report["unrecorded_permits"] == 0 and report["calls"] == (
                12 if case == "twelve" else 6
            ), report
            if phase == "original":
                assert report["status"] == "failed" and code in (1, "timeout"), (
                    phase,
                    case,
                    code,
                    report,
                )
                if case == "twelve":
                    assert report["unrecorded_calls"], report
            else:
                assert (
                    report["status"] == "passed" and code == 0 and not report["unrecorded_calls"]
                ), report
            print(
                json.dumps(
                    {
                        "phase": phase,
                        "case": case,
                        "delay_per_commit": delay,
                        "exit": code,
                        "summary": report,
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
