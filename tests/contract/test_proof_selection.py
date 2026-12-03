"""Exercise the default collection and the commands used by the hosted proof jobs."""

import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.integration.test_catalogue_generated import (
    DEFAULT_SHARDS,
    exercise_examples,
    histories_for,
)

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
HISTORY = "tests/integration/test_catalogue_generated.py::"


def collected(*selection):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "--no-cov",
            "-q",
            "--color=no",
            *selection,
        ],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return {
        line for line in result.stdout.splitlines() if line.startswith("tests/") and "::" in line
    }


def test_default_and_proof_partition_the_whole_suite():
    default = collected()
    proof = collected("-m", "proof")
    whole = collected("-m", "")
    assert default.isdisjoint(proof)
    assert default | proof == whole
    for store in ("sqlite", "postgres"):
        sample = {n for n in default if n.startswith(HISTORY) and f"-{store}-" in n}
        exhaustive = {n for n in proof if n.startswith(HISTORY) and f"-{store}-" in n}
        assert len(sample) >= 5
        assert len(exhaustive) >= 50
        assert {n.replace(f"-{store}-", f"-{store}-proof-") for n in sample} <= exhaustive


def test_seeded_sample_exercises_the_variable_boundary_classes():
    samples = []
    for shard in DEFAULT_SHARDS:
        exercise_examples(shard, histories_for(shard), samples.append)
    assert len(set(samples)) >= 10
    assert {s.gap for s in samples} == {0, 1, 2, 3}
    assert {s.different for s in samples} == {False, True}
    offsets = [s.switch - (s.start + s.width) for s in samples]
    assert min(offsets) < 0 < max(offsets) and 0 in offsets


@pytest.mark.parametrize("store", ["sqlite", "postgres"])
def test_hosted_proof_command_fails_on_empty_selection_and_runs_its_store(pytester, store):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"][
        f"{store}-proof"
    ]
    (step,) = [s for s in job["steps"] if "pytest" in s.get("run", "")]
    assert not job.get("continue-on-error") and not step.get("continue-on-error")
    command = shlex.split(step["run"])
    assert command[:4] == ["uv", "run", "--no-sync", "pytest"]
    probe = pytester.makepyfile("""
        import pytest

        def test_ordinary():
            pass

        @pytest.mark.proof
        def test_sqlite():
            pass

        @pytest.mark.proof
        @pytest.mark.postgres
        def test_postgres():
            pass
    """)
    args = ["-c", str(ROOT / "pyproject.toml"), *command[4:], "-v"]
    empty = pytester.runpytest_subprocess(*args, f"{probe}::test_ordinary")
    assert empty.ret == pytest.ExitCode.NO_TESTS_COLLECTED
    positive = pytester.runpytest_subprocess(*args, str(probe))
    assert positive.ret == pytest.ExitCode.OK
    positive.assert_outcomes(passed=1, deselected=2)
    positive.stdout.fnmatch_lines([f"*::test_{store} PASSED*"])
