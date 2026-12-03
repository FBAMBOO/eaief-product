"""Verify that unfinished calls and finalizers fail through the normal pytest configuration."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
PROBE = "tests/contract/probes/stalled_item.py"


@pytest.mark.parametrize("node", ["test_stall_in_call", "test_stall_in_teardown"])
def test_stalled_item_exits_with_stacks_and_healthy_item_passes(node):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "--color=no",
            "-v",
            "-o",
            "faulthandler_timeout=2",
            f"{PROBE}::test_healthy",
            f"{PROBE}::{node}",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "test_healthy PASSED" in result.stdout
    assert f"{node} PASSED" not in result.stdout
    for diagnostic in (
        f"Stalled pytest item: {PROBE}::{node}",
        "Pending asyncio task:",
        "in unfinished",
        "Timeout (",
        "in blocked_worker",
        "in run_until_complete",
        "most recent call first",
    ):
        assert diagnostic in result.stderr, result.stderr
