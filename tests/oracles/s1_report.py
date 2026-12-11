"""Report the two S1 error rates per store on complete runs, including with pytest-xdist."""

import json
from collections import defaultdict

import pytest

from tests.oracles.s1_verification import key, score


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    if exitstatus or hasattr(session.config, "workerinput"):
        return
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if reporter is None:
        return
    by_store = defaultdict(list)
    required = set()
    for report in reporter.stats.get("passed", ()):
        for name, value in report.user_properties:
            if name == "S1_verification":
                store, complete, entries = json.loads(value)
                if complete:
                    required.add(store)
                by_store[store].extend(entries)
    for store, entries in sorted(by_store.items()):
        construction = key()
        if len(entries) < len(construction) and store not in required:
            reporter.write_line(
                f"S1 {store}: partial selection, {len(entries)}/{len(construction)} answers"
            )
            continue
        raw, delivered = score(entries, construction)
        for form, matrix in (("raw", raw), ("delivered", delivered)):
            wrong, refused = matrix.rates()
            reporter.write_line(
                f"S1 {store} {form}: {matrix.counts()}, unsupported delivery {wrong}, false refusal {refused}"
            )
        if any(delivered.rates()):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
