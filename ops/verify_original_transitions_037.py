"""Compare every original paired key, including regressions displaced to previously correct cases."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    folder = OUT.parent
    reports = {v: ref(folder / f"remediation-{v}/review/overall-gate.json") for v in ("035", "037")}
    data = {v: read(checked(pin)) for v, pin in reports.items()}
    details, counts = [], {}
    for mode in ("fixed", "free"):
        arms = {v: {(r["task"], r["seed"], r["arm"]): r for r in d["regimes"][mode]["keys"]}
                for v, d in data.items()}
        assert set(arms["035"]) == set(arms["037"]) and len(arms["035"]) == 144
        counts[mode] = Counter()
        for task, seed, arm in sorted(arms["035"]):
            if arm != "baseline":
                continue
            baseline = arms["035"][task, seed, arm]
            new_base = arms["037"][task, seed, arm]
            assert (baseline["expected"], baseline["actual"], baseline["correct"]) == (new_base["expected"], new_base["actual"], new_base["correct"])
            pair = {}
            for version in arms:
                full = arms[version][task, seed, "D_full"]
                assert full["expected"] == baseline["expected"]
                right, control_right = full["correct"], baseline["correct"]
                state = "both" if right and control_right else "gain" if right else "harm" if control_right else "neither"
                pair[version] = dict(state=state, full_letter=full["actual"], full_raw=full["raw"],
                                     baseline_raw=arms[version][task, seed, arm]["raw"])
            counts[mode][pair["035"]["state"] + "_to_" + pair["037"]["state"]] += 1
            details.append(dict(mode=mode, task=task, seed=seed, expected=baseline["expected"],
                                baseline_letter=baseline["actual"], versions=pair))
    assert len(details) == 144 and all(sum(c.values()) == 72 for c in counts.values())
    assert sum(row["versions"]["035"]["state"] == "harm" for row in details) == 8
    return immutable(folder / "remediation-037/review/original-transitions.json",
                     dict(program=ref(Path(__file__).resolve()), grades=reports, counts=counts, keys=details))


if __name__ == "__main__":
    print(verify())
