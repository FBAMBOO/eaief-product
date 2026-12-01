"""Reconcile every original paired decision against 030 and the new blind and budget observations."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify(version):
    assert version in ("031","032")
    base = OUT.parent/("remediation-"+version)
    root = ref(OUT.parent/"remediation-031/diagnosis/independent.json")
    origin = read(checked(root))
    grade = ref(base/"review/overall-gate.json")
    score = read(checked(grade))
    candidate = ref(OUT.parent/("release-"+version)/"candidate/EAIEF-REF.zip")
    assert score["candidate"] == candidate and score["margin"] == -0.05
    budget = ref(base/"budget/review.json")
    limits = read(checked(budget))
    assert limits["candidate"] == candidate
    blind = ref(base/("review/blind-retrieval.json" if version=="031" else "review/blind-fresh.json"))
    transfer = read(checked(blind))
    assert transfer["candidates"][version] == candidate
    stages = {}
    for mode in ("fixed","free"):
        matrix = score["regimes"][mode]
        cells = {(r["task"],r["seed"],r["arm"]):r for r in matrix["keys"]}
        prior = [r for r in origin["paired"] if r["mode"]==mode]
        assert len(cells) == 144 and len(prior) == 72
        transitions = []
        for row in prior:
            task, seed = row["task"], row["seed"]
            full, control = (cells[task,seed,a] for a in ("D_full","baseline"))
            assert full["expected"] == control["expected"] == row["gold"] and control["actual"] == row["baseline"]
            assert full["previous_raw"] == row["raw"][1] and control["previous_raw"] == row["raw"][0]
            pair = {(True,True):"both_correct",(True,False):"gain",(False,True):"harm",(False,False):"both_wrong"}
            state = pair[full["correct"],control["correct"]]
            transitions.append(dict(task=task,seed=seed,previous=row["result"],current=state,expected=row["gold"],
                baseline=row["baseline"],original_full=row["full"],candidate_full=full["actual"],
                candidate_raw=full["raw"],control_raw=control["raw"]))
        new = Counter(r["current"] for r in transitions)
        assert new["both_correct"] + new["gain"] == matrix["arm_scores"]["D_full"]
        assert new["both_correct"] + new["harm"] == matrix["arm_scores"]["baseline"]
        criterion = matrix["paired_ci95"][0] >= -0.05
        assert criterion == matrix["noninferior"]
        comparison = transfer["comparisons"][mode]["contrasts"][version+"_retrieval"]
        stages[mode] = dict(original_counts=new,noninferior=criterion,ci95=matrix["paired_ci95"],
            original_harms_repaired=sum(r["previous"]=="harm" and r["current"]=="both_correct" for r in transitions),
            blind_counts=comparison["paired"],blind_ci95=comparison["ci95"],blind_noninferior=comparison["noninferior"],
            original_transitions=transitions)
    assert score["all_noninferior"] == all(s["noninferior"] for s in stages.values())
    return immutable(base/"review/retrieval-transitions.json",dict(version=version,
        program=ref(Path(__file__).resolve()),candidate=candidate,original_diagnosis=root,original_grade=grade,
        boundary=budget,new_blind=blind,stages=stages,original_criterion_passed=score["all_noninferior"],
        blind_transfer_supported=all(s["blind_noninferior"] for s in stages.values()),
        prior_admissions_preserved=limits["prior_admissions_preserved"]))


if __name__=="__main__":
    print(verify(sys.argv[1]))
