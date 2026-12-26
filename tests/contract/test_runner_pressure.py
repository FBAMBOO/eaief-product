"""Check the JUnit artifact delivered by two workers without real waits."""

from pathlib import Path
from xml.etree import ElementTree

import pytest

pytestmark = pytest.mark.contract


def test_pressure_in_retained_report(pytester):
    for directory, total, load in (
        ("before", 23, "1.00"),
        ("setup", 25, "0.90"),
        ("after", 31, "0.75"),
        ("partial", 31, "0.75"),
    ):
        root = pytester.path / directory
        (root / "pressure").mkdir(parents=True)
        for index, resource in enumerate(("io", "cpu", "memory"), start=1):
            if directory == "partial" and resource == "cpu":
                continue
            full = 10 if directory == "partial" and resource == "io" else total // 2
            (root / "pressure" / resource).write_text(
                f"some avg10=0.00 avg60=0.00 avg300=0.00 total={total * index}\n"
                f"full avg10=0.00 avg60=0.00 avg300=0.00 total={full}\n",
                encoding="ascii",
            )
        (root / "loadavg").write_text(f"{load} 2.00 {total} 2/50 123\n", encoding="ascii")

    pytester.makeconftest(f"""
        import sys
        from pathlib import Path
        import pytest

        sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
        from tests import runner_pressure
        def pytest_configure(config):
            runner_pressure._PROC = Path("before")
            config.pluginmanager.register(runner_pressure)

        def pytest_sessionfinish():
            runner_pressure._PROC = Path("after")

        @pytest.hookimpl(wrapper=True, tryfirst=True)
        def pytest_runtest_protocol(item):
            runner_pressure._PROC = Path("before")
            return (yield)

        def pytest_runtest_setup():
            runner_pressure._PROC = Path("setup")

        @pytest.hookimpl(wrapper=True, trylast=True)
        def pytest_runtest_makereport(item):
            report = yield
            # Control the three real report durations without depending on runner speed.
            report.duration = 0.25
            if item.name in ("test_slow", "test_missing", "test_partial", "test_boundary"):
                if report.when == "call":
                    report.duration = 4.50 if item.name == "test_boundary" else 4.51
            if report.when == "teardown":
                ends = {{"test_missing": "absent", "test_partial": "partial"}}
                runner_pressure._PROC = Path(ends.get(item.name, "after"))
            return report
    """)
    pytester.makepyfile("""
        import pytest

        def test_slow(): pass
        def test_fast(): pass
        def test_boundary(): pass
        def test_missing(): pass
        def test_partial(): pass
        def test_failure(): assert False

        @pytest.fixture
        def broken():
            yield
            raise ValueError("teardown control")

        def test_teardown(broken): pass

        @pytest.fixture
        def missing_setup():
            raise ValueError("setup control")

        def test_setup(missing_setup): pass
    """)
    result = pytester.runpytest_subprocess("-n", "2", "--dist=worksteal", "--junitxml=result.xml")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=6, failed=1, errors=2)
    assert result.stdout.str().count("Runner pressure session deltas:") == 1
    cases = ElementTree.parse(pytester.path / "result.xml").findall(".//testcase")
    properties = {
        case.get("name"): [
            prop.get("value")
            for prop in case.findall("properties/property[@name='runner_pressure_delta']")
        ]
        for case in cases
    }
    assert properties["test_fast"] == properties["test_boundary"] == []
    expected = (
        "io_some_us=8 io_full_us=4 cpu_some_us=16 cpu_full_us=4 "
        "memory_some_us=24 memory_full_us=4 load1=-0.25 load5=+0.00 load15=+8.00"
    )
    assert f"Runner pressure session deltas: {expected}" in result.stdout.str()
    for name in ("test_slow", "test_failure", "test_setup", "test_teardown"):
        (value,) = properties[name]
        worker, figures = value.split(" ", 1)
        assert worker in {"worker=gw0", "worker=gw1"}
        assert figures == expected
    (partial,) = properties["test_partial"]
    assert partial.split(" ", 1)[1] == (
        "io_some_us=8 io_full_us=unavailable cpu_some_us=unavailable cpu_full_us=unavailable "
        "memory_some_us=24 memory_full_us=4 load1=-0.25 load5=+0.00 load15=+8.00"
    )
    (missing,) = properties["test_missing"]
    assert missing.count("=unavailable") == 9
    # Jobs without a JUnit artifact must still show the same figures in each failure.
    output = result.stdout.str()
    assert output.count(" Runner pressure ") == 3
    for name in ("test_failure", "test_setup", "test_teardown"):
        (value,) = properties[name]
        section = output.split(f" {name} ", 1)[1].split(" Runner pressure ", 1)[1]
        assert section.splitlines()[1] == value
