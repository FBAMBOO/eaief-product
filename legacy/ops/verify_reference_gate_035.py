"""Score the installed 035 native results against the original keys and compare the two release objects."""
from collections import Counter
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_retrieval_gate_034 import original, inspect, literal_ids, native, vocabulary, MODEL
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-035"


def verify():
    raw = ref(AREA / "gate/end.json")
    end = read(checked(raw))
    plan = read(checked(end["registration"]))
    prior = read(checked(plan["previous_gate"]))
    previous_score = ref(OUT.parent / "remediation-034/review/overall-gate.json")
    grade = read(checked(previous_score))
    assert plan["parent_protocol"] == prior["registration"] and plan["sources"] == read(checked(prior["registration"]))["sources"]
    assert grade["candidate"] == prior["candidate"] and grade["sealed"] == plan["previous_gate"]
    assert end["candidate"] == plan["candidate"] == ref(OUT.parent / "release-035/candidate/EAIEF-REF.zip")
    with ZipFile(checked(plan["candidate"])) as current, ZipFile(checked(prior["candidate"])) as parent:
        names = set(parent.namelist()) | set(current.namelist())
        changed = {n for n in names if n not in parent.namelist() or n not in current.namelist() or parent.read(n) != current.read(n)}
    prefix = "integrations/20261130/context-inspector/"
    assert changed == {"inventory.json", *(prefix+n for n in ("workspace.py", "development-components.json", "reviewed_native_model.py"))}
    old = original.inspect_prompt, original.native_tokens
    original.inspect_prompt, original.native_tokens = inspect, literal_ids
    try:
        groups = {m: original.regime(m, plan, end, version="034") for m in original.MODES}
    finally:
        original.inspect_prompt, original.native_tokens = old
    vocab = vocabulary(MODEL)
    comparisons = {}
    for mode, panel in groups.items():
        rows = load(end["regimes"][mode]["rows"])
        anchors = load(prior["regimes"][mode]["rows"])
        assert set(rows) == set(anchors) and len(rows) == 144
        totals = Counter()
        for key, (_, row, _, _) in rows.items():
            old_row = anchors[key][1]
            observed = native("literal", row, vocab)
            totals.update(keys=1, exact_utf8=int(observed["exact"]), same_input=int(row["receipt"]["body"]==old_row["receipt"]["body"]),
                same_output=int(row["delivery"]["response"]["content"]==old_row["delivery"]["response"]["content"]),
                same_sources=int(all(row[f]==old_row[f] for f in ("evidence","options","source_pins","operations","source_length"))))
        assert totals["exact_utf8"] == totals["keys"] and panel["noninferior"] == (panel["paired_ci95"][0] >= grade["margin"])
        comparisons[mode] = totals
    return immutable(AREA / "review/overall-gate.json", dict(program=ref(Path(__file__).resolve()), candidate=end["candidate"],
        registration=end["registration"], sealed=raw, parent_review=previous_score, model_sha256=grade["model_sha256"],
        registered_at=plan["registered_at"], completed_at=end["finished"], margin=grade["margin"], regimes=groups,
        all_noninferior=all(p["noninferior"] for p in groups.values()), comparisons=comparisons,
        scope="Native original replay on 035. Fresh 034 holdout retains its distinct package identity."))


if __name__ == "__main__":
    print(verify())
