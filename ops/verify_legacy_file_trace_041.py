"""Independently join the kernel file-open, read and write observations by handle and operation window."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent/"remediation-041/legacy-file-trace"


def instant(value):
    return datetime.fromisoformat(value.replace("Z","+00:00"))


def verify():
    end = ref(AREA/"end.json")
    run = read(checked(end))
    plan = read(checked(run["registration"]))
    assert plan["verifier"] == ref(Path(__file__).resolve())
    checked(plan["program"])
    checked(plan["session"])
    prior = read(checked(plan["prior"]))
    previous = read(checked(prior["raw"]))
    assert plan["candidate"] == prior["candidate"] and plan["pid_filter"] == "EVENT_FILTER_TYPE_PID"
    stages = []
    for old, pin in zip(previous["cases"],run["stages"],strict=True):
        stage = read(checked(pin))
        reference = read(checked(old["observed"]))["operations"]
        ops = stage["operations"]
        assert [r["name"] for r in ops] == ["calibration","read","preview"]
        assert [r["result"] for r in ops[1:]] == [r["output"] for r in reference]
        assert stage["registration"] == run["registration"] and stage["before"] == stage["after"]
        assert stage["events_lost"] == stage["buffers_lost"] == 0
        handles = {}
        groups = {r["name"]:Counter() for r in ops}
        for event in stage["events"]:
            key = event["object"]
            if event["id"] in (12,30) and "path" in event:
                handles[key] = event["path"]
            if event["id"] in (15,16):
                file = handles.get(key,"<unresolved>")
                at = instant(event["at"])
                for operation in ops:
                    if instant(operation["start"]) <= at <= instant(operation["end"]):
                        side = ("database" if file == stage["database"] else
                                "calibration" if file == "positive-control.bin" else "other")
                        action = "read" if event["id"] == 15 else "write"
                        counts = groups[operation["name"]]
                        counts[side+"_"+action] += 1
                        counts[side+"_"+action+"_requested_bytes"] += event["requested_bytes"]
            if event["id"] == 14:
                handles.pop(key,None)
        assert min(groups["calibration"]["calibration_"+k] for k in ("read","write")) >= 1
        for op in ("read","preview"):
            assert groups[op]["database_read"] > 0 and groups[op]["database_write"] == 0
        stages.append(dict(raw=pin,pid=stage["pid"],database=stage["database"],operations=groups,
                           loss=stage["events_lost"]+stage["buffers_lost"]))
    assert len({v["pid"] for v in stages}) == len(stages) == 2
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),end=end,
        candidate=plan["candidate"],stages=stages,legal_read_file_io="PASS",complete_original_case="PARTIAL",
        scope="Windows file requests on synthetic workers before and after backup. Byte counts are requested IO sizes. File opens bind the kernel file object to the measured database. This does not score other AC-02-N branches."))


if __name__ == "__main__":
    print(verify())
