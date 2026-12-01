"""Restate the fixed-budget business comparison using independently rescored AC-18 source runs."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_root_causes_025 import REVIEW, immutable
from verify_system_shard_completion import key, lines, pin, read, ref


def verify():
    first = REVIEW / "original-business-recalculation.json"
    correction = REVIEW / "b24-rescored-024-025.json"
    base, scoring = read(first), read(correction)["versions"]
    rows = lines(pin(base["keys"]))
    keys = {version: {key(r): r for r in scoring[version]["keys"]} for version in ("024","025")}
    expected = {key(r) for r in rows if r["task"] == "T-AC-18"}
    assert len(expected) == 42 and keys["024"].keys() == keys["025"].keys() == expected
    assert scoring["025"]["candidate"] == base["candidate"]
    assert scoring["024"]["candidate"] == read(pin(base["previous"]))["candidate"]

    by_task, by_cause = defaultdict(Counter), defaultdict(Counter)
    transitions, failures = Counter(), Counter()
    changed = 0
    for r in rows:
        k = key(r)
        before, now = r["prior"], r["current"]
        if k in expected:
            a, b = keys["024"][k], keys["025"][k]
            assert a["correct"] is before and b["model_pin"] == now["model"]
            assert b["correct"] is b["corrected"]["joint"] and now["passed"] is b["original"]["joint"]
            pin(b["native"])
            changed += now["passed"] != b["correct"]
            now.update(passed=b["correct"], source_recalculation=ref(correction), native_database=b["native"])
        if before is None:
            assert now is None and k[0] == "T-AC-11"
            transition = "unmeasured"
        elif now["passed"]:
            transition = "both_met" if before else "gained"
        else:
            transition = "lost" if before else "both_failed"
            failures[k[0]] += 1
        assert k in expected or transition == r["transition"]
        r["transition"] = transition
        transitions[transition] += 1
        by_task[k[0]][transition] += 1
        if r["cause_024"]:
            assert before is False
            by_cause[r["cause_024"]][transition] += 1
    assert sum(transitions.values()) == base["eligible"] == len(rows) == len({key(r) for r in rows})
    assert transitions["gained"]+transitions["both_failed"] == 557 and transitions["lost"]+transitions["both_met"] == 409
    output = REVIEW / "business-comparison-025-restated.jsonl.gz"
    data = gzip.compress(b"".join((json.dumps(r,sort_keys=True,separators=(",",":"))+"\n").encode() for r in rows),mtime=0)
    if not output.exists():
        with output.open("xb") as target:
            target.write(data)
    assert output.read_bytes() == data
    return immutable(REVIEW/"restated-business-recalculation.json", dict(
        program=ref(Path(__file__).resolve()),candidate=base["candidate"],previous=base["previous"],standard=base["standard"],
        original=ref(first),correction=ref(correction),keys=ref(output),changed=changed,eligible=base["eligible"],
        verified_business=base["verified_business"],unmeasured=transitions["unmeasured"],
        met=transitions["gained"]+transitions["both_met"],failed=transitions["lost"]+transitions["both_failed"],
        by_original_cause=by_cause,per_task=by_task,transitions=transitions,
        remaining_by_task=sorted(failures.items(),key=lambda pair:(-pair[1],pair[0]))))


if __name__ == "__main__":
    print(verify())
