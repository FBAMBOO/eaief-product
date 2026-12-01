"""Compare 035/7B baseline receipts with matched empty, single-line source receipts."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


AREA = OUT.parent / "remediation-040/serialized-source"


def extract(prompt):
    lead, source = prompt.split("Authorized records:\n")
    line, tail = source.split("\nQuestion:\n")
    return lead, json.loads(line), tail


def compare():
    grade = ref(AREA / "review.json")
    summary = read(checked(grade))
    end = read(checked(summary["sealed"]))
    plan = read(checked(summary["registration"]))
    original = read(checked(plan["original"]))
    rows = []
    with closing(sqlite3.connect(checked(end["raw"]).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for mode in ("fixed", "free"):
            historical = load(original["regimes"][mode]["rows"])
            for entry in summary["keys"]:
                condition = entry["condition"]
                if entry["mode"] != mode or condition not in ("empty_original_json", "empty_neutral_json"):
                    continue
                task, seed = entry["task"], entry["seed"]
                base_hash, base, _, _ = historical[task, "baseline", seed]
                raw, digest = db.execute("select raw,sha256 from cells where mode=? and task=? and seed=? and condition=?",
                                         (mode, task, seed, condition)).fetchone()
                assert digest == entry["native_raw"]
                after = json.loads(raw)
                old_head, old_source, old_tail = extract(base["prompt"])
                new_head, new_source, new_tail = extract(after["prompt"])
                assert (old_head, old_tail) == (new_head, new_tail)
                delta = sorted(k for k in old_source if old_source[k] != new_source[k])
                assert old_source.keys() == new_source.keys() and delta == ["root", "scope"]
                assert old_source["text"] == new_source["text"] == "No retrieved records."
                changed = base["prompt"].replace(json.dumps(old_source["scope"]), json.dumps(new_source["scope"]))
                changed = changed.replace(json.dumps(old_source["root"]), json.dumps(new_source["root"]))
                assert changed.encode() == after["prompt"].encode()
                control_old = {k: v for k, v in base["receipt"]["body"].items() if k != "prompt"}
                control_new = {k: v for k, v in after["body"].items() if k != "prompt"}
                assert control_old == control_new and control_old["seed"] == seed
                a, b = base["delivery"]["response"], after["response"]
                assert a["model"] == b["model"] and not a["truncated"] and not b["truncated"]
                rows.append(dict(mode=mode, task=task, seed=seed, condition=condition, gold=entry["gold"],
                                 baseline=a["content"].strip(), observed=b["content"].strip(), exact_changed_fields=delta,
                                 before={k: old_source[k] for k in delta}, after={k: new_source[k] for k in delta},
                                 baseline_raw=base_hash, matched_raw=digest))
    assert len(rows) == 16
    return immutable(AREA / "empty-locator-pairs.json", dict(program=ref(Path(__file__).resolve()), review=grade,
                     original=plan["original"], model=summary["descriptor"], pairs=rows))


if __name__ == "__main__":
    print(compare())
