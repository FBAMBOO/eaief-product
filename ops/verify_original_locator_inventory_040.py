"""Inventory the rendered source-identity suffixes in all frozen 035/7B original requests."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    area = OUT.parent / "remediation-040/serialized-source"
    registration = ref(area / "registration.json")
    plan = read(checked(registration))
    subject = read(checked(plan["original"]))
    counts = {}
    for mode in ("fixed", "free"):
        rows = load(subject["regimes"][mode]["rows"])
        by_arm = Counter()
        for (task, arm, _), (_, row, _, _) in rows.items():
            scope = f"{task}.{arm}"
            root = f"snapshot/{scope}"
            assert len(row["evidence"]) == 1
            source = row["evidence"][0]
            assert (source["scope"], source["root"]) == (scope, root)
            prompt = row["delivery"]["response"]["prompt"]
            assert prompt == row["prompt"] and prompt.count(scope) >= 2 and root in prompt
            by_arm[arm] += 1
        assert by_arm == {"baseline": 72, "D_full": 72}
        counts[mode] = by_arm
    return immutable(area / "original-locator-inventory.json",
                     dict(program=ref(Path(__file__).resolve()), registration=registration,
                          original=plan["original"], exact_empty_pairs=ref(area / "empty-locator-pairs.json"),
                          rendered_with_task_and_arm_in_scope_and_root=counts))


if __name__ == "__main__":
    print(verify())
