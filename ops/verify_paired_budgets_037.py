"""Reproduce the original paired thresholds from integer success counts and sealed item decisions."""
from collections import Counter,defaultdict
from math import isclose
from pathlib import Path
from random import Random
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-037"


def resample(rows,nclusters,expected):
    pairs=defaultdict(dict);groups=defaultdict(list)
    for ident,seed,cluster,arm,correct in rows:
        arms=pairs[cluster,ident,seed];assert arm not in arms
        arms[arm]=correct
    assert len(pairs)==72
    for (cluster,_,_),arms in pairs.items():
        assert set(arms)=={"D_full","baseline"}
        groups[cluster].append(int(arms["D_full"])-int(arms["baseline"]))
    assert len(groups)==nclusters and all(len(v)==72//nclusters for v in groups.values())
    net=[sum(groups[k]) for k in sorted(groups)]
    rng=Random(9246);observed=Counter()
    for _ in range(10000):
        observed[sum(net[int(rng.random()*nclusters)] for _ in range(nclusters))]+=1
    ordered=sorted(observed.elements())
    bounds=[ordered[249],ordered[9749]]
    assert all(isclose(k/72,e,abs_tol=1e-12) for k,e in zip(bounds,expected,strict=True))
    return dict(keys=72,clusters=nclusters,benefited=sum(v==1 for group in groups.values() for v in group),
                harmed=sum(v==-1 for group in groups.values() for v in group),net=sum(net),
                ci95_num_over_72=bounds,noninferior=bounds[0]*100>=-5*72)


def verify():
    results={};sources={}
    for track,version in (("rendering","037"),("model-capability","035")):
        work=BASE/track
        original=ref((BASE if track=="rendering" else work)/"review/overall-gate.json")
        blind=ref(work/"review/blind-fresh.json")
        a,b=read(checked(original)),read(checked(blind))
        assert a["model_sha256"]==b["weights"];sources[track]=[original,blind]
        for m in ("fixed","free"):
            src=a["regimes"][m]
            old=[(r["task"],r["seed"],r["task"],r["arm"],r["actual"]==r["expected"]) for r in src["keys"]]
            new=[(r["id"],r["seed"],r["pair"],r["arm"],r["actual"]==r["target"]) for r in b["items"] if r["mode"]==m and r["version"]==version]
            actual=resample(old,24,src["paired_ci95"])
            contrast=b["comparisons"][m]["contrasts"][version+"_retrieval"]
            fresh=resample(new,6,contrast["ci95"])
            assert actual["noninferior"]==src["noninferior"] and fresh["noninferior"]==contrast["noninferior"]
            results[track+"/"+m]=dict(original=actual,blind=fresh)
    return immutable(BASE/"review/paired-budgets.json",dict(program=ref(Path(__file__).resolve()),inputs=sources,results=results,
        rule="Fully paired success differences. Sample 24 task clusters (original) or 6 family clusters (blind) with replacement. 10000 resamples with seed 9246. The integer lower bound divided by 72 must be at least -0.05."))


if __name__=="__main__":print(verify())
