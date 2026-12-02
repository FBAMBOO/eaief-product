"""Exercise the repository's collection hook through actual pytest collection."""

import pytest

from tests.conftest import pytest_collection_modifyitems

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    ("module_mark", "test_mark", "missing"),
    [("ac", "", "case"), ("", "case", "ac"), ("ac", "case", None), ("", "", None)],
)
def test_collection_requires_both_acceptance_markers(pytester, module_mark, test_mark, missing):
    import inspect

    pytester.makeconftest("import pytest\n" + inspect.getsource(pytest_collection_modifyitems))
    pytester.makeini("[pytest]\nmarkers =\n    ac(id)\n    case(id)")
    source = "import pytest\n"
    if module_mark:
        source += f"pytestmark = pytest.mark.{module_mark}('criterion')\n"
    if test_mark:
        source += f"@pytest.mark.{test_mark}('example')\n"
    source += "def test_example(): pass\n"
    pytester.makepyfile(test_sample=source)
    result = pytester.runpytest_subprocess("--collect-only", "-q")
    if missing:
        assert result.ret == pytest.ExitCode.USAGE_ERROR
        result.stderr.fnmatch_lines([f"*test_sample.py::test_example: missing {missing} marker*"])
    else:
        assert result.ret == pytest.ExitCode.OK
        result.stdout.fnmatch_lines(["*1 test collected*"])
