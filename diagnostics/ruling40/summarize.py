"""Publish counts from the default JUnit and observations, keeping the raw measurements."""

import json
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

folder = Path(sys.argv[1])
raw = folder / "raw"
dest = folder / "delivered"
dest.mkdir(exist_ok=True)
cases = ElementTree.parse(raw / "default.xml").findall(".//testcase")
events = [
    json.loads(line) for line in (raw / "events.jsonl").read_text(encoding="utf-8").splitlines()
]
selection = next(e["nodeids"] for e in events if e["event"] == "selected")
returns = [e for e in events if e["event"] == "change-return"]
timeouts = [e for e in events if e["event"] == "delivered-timeout"]
errors = [e for e in events if e["event"] == "probe-error"]
clock_dumps = [e["id"] for e in events if e["event"] == "deadline-clock"]
failures = []
witness = Counter()
passed = skipped = 0
for case in cases:
    cls, name = case.get("classname"), case.get("name")
    if case.find("skipped") is not None:
        skipped += 1
        continue
    err = case.find("failure")
    if err is None:
        err = case.find("error")
    for target in ("test_source_hardlinks", "test_source_registry"):
        if cls.split(".")[-1] == target:
            witness[target] += 1
    if err is None:
        passed += 1
    else:
        failures.append(
            {"test": f"{cls}::{name}", "message": err.get("message"), "trace": err.text}
        )

summary = {
    "pytest_exit_code": json.loads((raw / "default-exit.json").read_text())["pytest_exit_code"],
    "coverage_at_observer_install": next(
        e["active"] for e in events if e["event"] == "coverage-at-observer-install"
    ),
    "arm": sys.argv[2],
    "rep": int(sys.argv[3]),
    "environment": events[0],
    "selected": len(selection),
    "junit_cases": len(cases),
    "passed": passed,
    "skipped": skipped,
    "failures": failures,
    "executed_witnesses": dict(witness),
    "probe_errors": errors,
    "after_catalogue_and_before_source": [
        e for e in events if e["event"] in ("after-catalogue", "before-source")
    ],
    "change_calls": len(returns),
    "retry_totals": dict(sum((Counter(e["retries"]) for e in returns), Counter())),
    "expiry_observations": [
        {
            "call": e["id"],
            "nodeid": e["nodeid"],
            "action": e["action"],
            "last_phase": e["last_phase"],
            "elapsed_s": e["elapsed_s"],
            "has_clock_dump": e["id"] in clock_dumps,
        }
        for e in timeouts
    ],
    "longest_activations": sorted(
        [e for e in returns if e["action"] == "admin.policy.activate"],
        key=lambda e: e["elapsed_s"],
        reverse=True,
    )[:3],
}
(dest / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(
    json.dumps(
        {
            k: summary[k]
            for k in (
                "arm",
                "rep",
                "selected",
                "junit_cases",
                "passed",
                "skipped",
                "executed_witnesses",
                "change_calls",
            )
        }
    )
)
assert (
    len(cases) == len(selection)
    and not errors
    and all(witness[k] for k in ("test_source_hardlinks", "test_source_registry"))
)
assert events[-1]["event"] == "session-end"
assert summary["coverage_at_observer_install"] is True
