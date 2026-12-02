from pathlib import Path

import pytest

pytestmark = pytest.mark.contract


def test_project_warning_gate_fails_dying_threads_and_unraisable_errors(pytester):
    config = Path(__file__).resolve().parents[2] / "pyproject.toml"
    probe = pytester.makepyfile("""
        import gc
        from threading import Thread

        def fail():
            raise RuntimeError("Synthetic worker failure")

        def test_worker():
            worker = Thread(target=fail)
            worker.start()
            worker.join()

        def test_finalizer():
            class Broken:
                def __del__(self):
                    raise RuntimeError("Synthetic finalizer failure")
            value = Broken()
            del value
            gc.collect()

        def test_healthy_worker():
            result = []
            worker = Thread(target=lambda: result.append("complete"))
            worker.start()
            worker.join()
            assert result == ["complete"]
    """)
    result = pytester.runpytest_subprocess("-c", str(config), "--no-cov", "-q", str(probe))
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(failed=2, passed=1)
    result.stdout.fnmatch_lines(["*PytestUnhandledThreadExceptionWarning*"])
    result.stdout.fnmatch_lines(["*PytestUnraisableExceptionWarning*"])
