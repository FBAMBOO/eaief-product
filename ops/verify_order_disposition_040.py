"""Independently recompute the original and held-out thresholds on the separately bound 036/7B object."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_paired_budgets_037 import resample
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-040"
AREA=BASE/"order-capability"


def verify():
    dev=ref(AREA/"development/review.json");screen=read(checked(dev))
    original=ref(AREA/"review/overall-gate.json");study=read(checked(original))
    descriptor=ref(AREA/"trial-weight-registration.json");subject=read(checked(descriptor))
    assert study["descriptor"]==descriptor and study["candidate"]==subject["candidate"]
    assert study["development_eligible"]==screen["eligible"] and study["margin"]==-.05
    panels={"identity":ref(BASE/"identity-transfer/review/blind-fresh.json")}
    if screen["eligible"]:panels["clearance"]=ref(AREA/"transfer/review/blind-fresh.json")
    result={};transitions={}
    for mode in ("fixed","free"):
        g=study["regimes"][mode]
        rows=[(r["task"],r["seed"],r["task"],r["arm"],r["actual"]==r["expected"]) for r in g["keys"]]
        original_match=resample(rows,24,g["paired_ci95"])
        assert original_match["noninferior"]==g["noninferior"]
        values=dict(original=dict(**original_match,full=g["arm_scores"]["D_full"],baseline=g["arm_scores"]["baseline"]))
        controls={(r["task"],r["seed"]):r for r in g["keys"] if r["arm"]=="baseline"}
        changed=[]
        for full in (r for r in g["keys"] if r["arm"]=="D_full"):
            task,seed=full["task"],full["seed"];baseline=controls[task,seed]
            assert baseline["actual"]==baseline["prior_actual"] and full["expected"]==baseline["expected"]
            if full["prior_actual"]==full["actual"]:continue
            changed.append(dict(task=task,seed=seed,expected=full["expected"],no_retrieval=baseline["actual"],
                old_full=full["prior_actual"],new_full=full["actual"],prior_native=full["parent_raw"],current_native=full["raw"]))
        transitions[mode]=changed
        for name,link in panels.items():
            p=read(checked(link));assert p["weights"]==study["model_sha256"]==subject["assets"]["weights"]
            assert p["versions"]==["036"]
            enrollment=read(checked(p["registrations"]["036"]))
            assert enrollment["candidates"]=={"036":subject["candidate"]}
            fidelity=p["fidelity"]["036"]
            assert fidelity["exact_input_utf8"]==fidelity["withdrawals_without_new_send"]==288
            entries=[r for r in p["items"] if r["mode"]==mode and r["version"]=="036"]
            obs=[(r["id"],r["seed"],r["pair"],r["arm"],r["actual"]==r["target"]) for r in entries]
            comparison=p["comparisons"][mode]["contrasts"]["036_retrieval"]
            checked_ci=resample(obs,6,comparison["ci95"])
            assert checked_ci["noninferior"]==comparison["noninferior"]
            score={arm:sum(r["actual"]==r["target"] for r in entries if r["arm"]==arm) for arm in ("D_full","baseline")}
            values[name]=dict(**checked_ci,full=score["D_full"],baseline=score["baseline"])
        result[mode]=values
    qualified=screen["eligible"] and study["all_noninferior"] and all(m["clearance"]["noninferior"] for m in result.values())
    return immutable(AREA/"review/joint-disposition.json",dict(program=ref(Path(__file__).resolve()),independent_integer_check=ref(Path(__file__).with_name("verify_paired_budgets_037.py")),
        subject=descriptor,package=subject["candidate"],model_sha256=study["model_sha256"],development=dev,original=original,
        held_out=panels,regimes=result,original_choice_changes=transitions,margin=-.05,development_eligible=screen["eligible"],formal_two_arm_pass=qualified,
        scope="Original 24 task clusters and each named, independently sealed six-family panel, analyzed separately per budget. The identity panel is a diagnostic of unresolved relationship decisions. Full matrix and F4 retain their own gates."))


if __name__=="__main__":print(verify())
