"""Reconcile each registered treatment's original retrieval losses and prospective transfer result."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

ROOT=OUT.parent/"remediation-037"


def decisions(group):
    keys={(r["task"],r["seed"],r["arm"]):r for r in group["keys"]}
    assert len(keys)==len(group["keys"])==144 and group["per_arm"]==72
    paired={}
    for (task,seed,arm),row in keys.items():
        if arm=="D_full":
            base=keys[task,seed,"baseline"]
            confidence=(bool(base["correct"]),bool(row["correct"]))
            paired[task,seed]=dict(control=confidence[0],full=confidence[1],control_raw=base["raw"],full_raw=row["raw"])
    assert len(paired)==72 and sum(r["control"] for r in paired.values())==group["arm_scores"]["baseline"]
    assert sum(r["full"] for r in paired.values())==group["arm_scores"]["D_full"]
    return paired


def verify(track):
    if track not in ("rendering","model-capability"):raise ValueError(track)
    folder=ROOT/track;version="037" if track=="rendering" else "035"
    links=dict(original=ref((ROOT if track=="rendering" else folder)/"review/overall-gate.json"),
               blind=ref(folder/"review/blind-fresh.json"),prior=ref(OUT.parent/"remediation-035/review/overall-gate.json"))
    original,blind,prior=(read(checked(links[k])) for k in ("original","blind","prior"))
    archive=ref(OUT.parent/("release-"+version)/"candidate/EAIEF-REF.zip")
    assert original["candidate"]==archive and original["model_sha256"]==blind["weights"] and original["margin"]==-.05
    assert read(checked(blind["registrations"][version]))["candidates"][version]==archive
    if track=="rendering":
        links["development"]=ref(ROOT/"source-locator/review.json")
        links["historical"]=ref(ROOT/"review/historical-admission.json")
        admissible=read(checked(links["development"]))["eligible_for_isolated_trial"] and read(checked(links["historical"]))["passed"]
        assert prior["model_sha256"]==original["model_sha256"]
    else:
        links["supply"]=original["source"];links["descriptor"]=original["descriptor"]
        desc=read(checked(links["descriptor"]))
        assert desc["assets"]["weights"]==original["model_sha256"]==read(checked(links["supply"]))["sha256"]!=prior["model_sha256"]
        admissible=True
    result={}
    for mode in ("fixed","free"):
        g=original["regimes"][mode];old=decisions(prior["regimes"][mode]);current=decisions(g)
        assert set(current)==set(old)
        lost={k for k,v in current.items() if v["control"] and not v["full"]}
        old_lost={k for k,v in old.items() if v["control"] and not v["full"]}
        tally=blind["scores"][mode]
        b=blind["comparisons"][mode]["contrasts"][version+"_retrieval"]
        assert g["noninferior"]==(g["paired_ci95"][0]>=-.05) and b["noninferior"]==(b["ci95"][0]>=-.05)
        repaired=sorted(k for k in old_lost if current[k]["full"])
        result[mode]=dict(original=g["arm_scores"],original_ci=g["paired_ci95"],gained=sum(v["full"] and not v["control"] for v in current.values()),
            original_lost=sorted(lost),remaining_from_035=sorted(lost&old_lost),new_losses=sorted(lost-old_lost),previous_full_repaired=repaired,
            previous_both_now_wrong=sorted(k for k in old_lost if not current[k]["full"] and not current[k]["control"]),
            prior_harms=[dict(task=k[0],seed=k[1],prior=old[k],observed=current[k]) for k in sorted(old_lost)],
            blind={arm:tally[version+"/"+arm]["frozen_correct"] for arm in ("baseline","D_full")},
            blind_per_arm=tally[version+"/D_full"]["n"],blind_ci=b["ci95"],blind_pairs=b["paired"],original_pass=g["noninferior"],blind_pass=b["noninferior"])
        assert result[mode]["blind_per_arm"]==72
    original_met=all(v["original_pass"] for v in result.values());blind_met=all(v["blind_pass"] for v in result.values())
    assert original_met==original["all_noninferior"] and blind_met==blind["all_noninferior"]
    disposition=("HOLD_DEVELOPMENT" if not admissible else "HOLD_ORIGINAL" if not original_met else
                 "HOLD_TRANSFER" if not blind_met else "ELIGIBLE_FOR_FULL_MATRIX")
    return immutable(folder/"review/disposition.json",dict(program=ref(Path(__file__).resolve()),track=track,
        candidate=archive,model=original["model_sha256"],links=links,development_admissible=admissible,original_met=original_met,
        blind_met=blind_met,outcome=disposition,regimes=result,formal_reference=ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip"),
        scope="Bound to the tested package and weight. Full product, other model registrations, and hosted qualification are independently gated."))


if __name__=="__main__":print(verify(sys.argv[1]))
