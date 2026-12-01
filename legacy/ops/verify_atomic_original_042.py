"""Recompute the original two-arm gate from byte-identical authorized 036 native requests."""
from collections import Counter
from pathlib import Path
from random import Random
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042"
def verify():
    prot=ref(AREA/"protocol.json");p=read(checked(prot));assert p["formal_original_checker"]==ref(Path(__file__).resolve())
    ip=ref(AREA/"input-review.json");ir=read(checked(ip));assert ir["protocol"]==prot and ir["whole_original_eligible_for_exact_reuse"]
    packets={(r["id"],r["mode"],r["arm"],r["seed"]):r for r in read(checked(ir["inputs"]["original"]))}
    end=read(checked(p["historical_original_end"]));old=read(checked(p["historical_original_grade"]));reg=read(checked(end["registration"]))
    assert old["sealed"]==p["historical_original_end"] and old["candidate"]==end["candidate"]==p["stock_package"] and old["descriptor"]==p["subject"]
    results={};details=[]
    for m in ("fixed","free"):
        fixed=read(checked(reg["sources"][m]["parent"]));gold=read(checked(fixed["preexisting_key"]));standard={v["id"]:v["expected"] for v in read(checked(fixed["standard"]))["tasks"]}
        source_pins=end["regimes"][m]["sources"];[checked(pin) for pin in source_pins];checked(fixed["synthetic_sources"])
        points={};tallies=Counter()
        for (i,a,s),(digest,row,_,_) in load(end["regimes"][m]["rows"]).items():
            pin=packets[i,m,a,s];assert pin["prior_raw"]==digest and pin["identical"] and pin["prior_body"]==pin["expected_body"]==row["receipt"]["sha256"]==row["delivery"]["body_sha256"]
            assert row["options"]["ABC".index(gold[i][str(s)])]==standard[i]
            response=row["delivery"]["response"];assert response["prompt"]==row["prompt"] and row["submitted_tokens"]==pin["tokens"]
            correct=response["content"].strip()==gold[i][str(s)] and not response["truncated"]
            points[i,a,s]=correct;tallies[a]+=int(correct)
            details.append(dict(id=i,mode=m,arm=a,seed=s,source_events=len(row["operations"]),native_record=digest,body_sha256=pin["expected_body"],correct=correct))
        tasks=sorted(standard);assert len(tasks)==24 and len(points)==144
        score=[sum(int(points[i,"D_full",s])-int(points[i,"baseline",s]) for s in (42,43,44)) for i in tasks]
        rng=Random(9246);boot=sorted(sum(rng.choices(score,k=24)) for _ in range(10000))
        ci=[boot[249]/72,boot[9749]/72];before=old["regimes"][m];assert all(abs(a-b)<1e-12 for a,b in zip(ci,before["paired_ci95"]))
        assert before["noninferior"]==(100*boot[249]>=-5*72)
        results[m]=dict(per_arm=72,correct=tallies,ci95=ci,noninferior=before["noninferior"],source_receipts=source_pins)
    assert len(details)==len(packets)==288
    return immutable(AREA/"original-review.json",dict(program=ref(Path(__file__).resolve()),protocol=prot,inputs=ip,actual_archived_run=p["historical_original_end"],
         physical_model_calls_reused=288,fresh_model_calls=0,regimes=results,all_noninferior=all(r["noninferior"] for r in results.values()),rows=details))

if __name__=="__main__":print(verify())
