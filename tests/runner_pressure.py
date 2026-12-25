"""Keep Linux runner pressure deltas in the retained JUnit reports (ruling 246.2)."""

from dataclasses import dataclass
from pathlib import Path

import pytest

_PROC = Path("/proc")
_RESOURCES = ("io", "cpu", "memory")
_LOAD = ("load1", "load5", "load15")
_session_start = pytest.StashKey()
_window = pytest.StashKey()


def _sample():
    # https://docs.kernel.org/accounting/psi.html — total is cumulative microseconds.
    values = {}
    for resource in _RESOURCES:
        try:
            lines = (_PROC / "pressure" / resource).read_text(encoding="ascii").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            kind, _, fields = line.partition(" ")
            if kind in ("some", "full"):
                for field in fields.split():
                    name, _, value = field.partition("=")
                    if name == "total" and value.isdecimal():
                        values[f"{resource}_{kind}_us"] = int(value)
    try:
        fields = (_PROC / "loadavg").read_text(encoding="ascii").split()
        values.update(dict(zip(_LOAD, map(float, fields[:3]), strict=True)))
    except (OSError, ValueError):
        pass
    return values


def _deltas(start, end):
    fields = []
    for resource in _RESOURCES:
        for kind in ("some", "full"):
            key = f"{resource}_{kind}_us"
            if key in start and key in end and end[key] >= start[key]:
                fields.append(f"{key}={end[key] - start[key]}")
            else:
                fields.append(f"{key}=unavailable")
    for key in _LOAD:
        # Load averages are gauges, so their changes can be negative.
        delta = f"{end[key] - start[key]:+.2f}" if key in start and key in end else "unavailable"
        fields.append(f"{key}={delta}")
    return " ".join(fields)


class _FailureSections:
    """Join the final worker sample to the report printed by the controller."""

    def __init__(self):
        self.failures = {}

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failures.setdefault(report.nodeid, report)
        if report.when == "teardown":
            failure = self.failures.pop(report.nodeid, None)
            if failure is not None:
                for name, value in report.user_properties:
                    if name == "runner_pressure_delta":
                        failure.sections.append(("Runner pressure", value))


def pytest_sessionstart(session):
    # Overlapping worker windows measure the same host. Never sum them.
    if not hasattr(session.config, "workerinput"):
        session.config.stash[_session_start] = _sample()
        session.config.pluginmanager.register(_FailureSections())


def pytest_terminal_summary(terminalreporter, config):
    if _session_start in config.stash:
        totals = _deltas(config.stash[_session_start], _sample())
        terminalreporter.write_line(f"Runner pressure session deltas: {totals}")


@dataclass
class _Window:
    start: dict[str, int | float]
    seconds: float = 0.0
    failed: bool = False


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    item.stash[_window] = _Window(_sample())
    try:
        return (yield)
    finally:
        del item.stash[_window]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item):
    report = yield
    window = item.stash[_window]
    window.seconds += report.duration
    window.failed |= report.failed
    if report.when == "teardown":
        # JUnit finalizes the item from this report, including across xdist.
        end = _sample()
        if window.failed or window.seconds > 5:
            worker = getattr(item.config, "workerinput", {}).get("workerid", "local")
            value = f"worker={worker} {_deltas(window.start, end)}"
            report.user_properties.append(("runner_pressure_delta", value))
    return report
