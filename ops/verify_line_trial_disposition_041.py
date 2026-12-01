"""Reconstruct all three 041 panels from individual answers using the predeclared cluster draws."""
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041"


def compare(rows,clusters):
    pairs=defaultdict(dict)
    for family,item,seed,arm,result in rows:
        pair=pairs[family,item,seed]
        assert arm in ("baseline","D_full") and arm not in pair
        pair[arm]=result
    assert len(pairs)==72 and all(len(p)==2 for p in pairs.values())
    diff=Counter()
    counts=Counter()
    for (family,_,_),cells in pairs.items():
        full,base=cells["D_full"],cells["baseline"]
        diff[family]+=int(full)-int(base)
        counts.update(full=int(full),baseline=int(base),gained=int(full and not base),lost=int(base and not full))
    assert len(diff)==clusters
    values=[diff[f] for f in sorted(diff)]
    random=Random(9246)
    draws=sorted(sum(random.choices(values,k=clusters)) for _ in range(10000))
    lower,upper=draws[249],draws[9749]
    return dict(counts,denominator=72,clusters=clusters,lower_count=lower,upper_count=upper,noninferior=100*lower>=-5*72)


def verify():
    inputs={k:ref(AREA/file) for k,file in (("original","original/independent-review.json"),("identity","identity-regression/review.json"),
                                            ("blind","blind/independent-review.json"))}
    original,identity,blind=(read(checked(inputs[k])) for k in ("original","identity","blind"))
    adapter=ref(AREA/"identity-regression/audited-review.json")
    assert read(checked(adapter))["assessment"]==inputs["identity"]
    standard=read(checked(blind["standard_score"]))
    panels={}
    for mode in ("fixed","free"):
        groups={}
        o=compare(((r["task"],r["task"],r["seed"],r["arm"],r["correct"]) for r in original["keys"] if r["mode"]==mode),24)
        assert o["lower_count"]==original["regimes"][mode]["original_gate"]["lower_count"]
        groups["original"]=o
        known=compare(((r["family"],r["id"],r["seed"],r["arm"],r["actual"]==r["target"]) for r in identity["keys"] if r["mode"]==mode),6)
        assert known["lower_count"]==identity["regimes"][mode]["ci_numerators"][0]
        groups["identity"]=known
        for v in ("036","041"):
            fresh=compare(((r["pair"],r["id"],r["seed"],r["arm"],r["actual"]==r["target"])
                           for r in standard["items"] if r["version"]==v and r["mode"]==mode),6)
            expected=blind["regimes"][mode]["integer_comparisons"][v+"_retrieval"]
            assert (fresh["lower_count"],fresh["noninferior"])==(expected["lower_count"],expected["noninferior"])
            groups["fresh_"+v]=fresh
        panels[mode]=groups
    return immutable(AREA/"row-index/joint-review.json",dict(program=ref(Path(__file__).resolve()),panels=panels,
        reviews=inputs,identity_assessor=adapter,protocol=ref(AREA/"native/protocol.json"),original_gate_pass=all(g["original"]["noninferior"] for g in panels.values()),
        independent_panel_pass=all(g["fresh_041"]["noninferior"] for g in panels.values()),
        prior_identity_panel_pass=all(g["identity"]["noninferior"] for g in panels.values()),
        scope="Local exploratory projection of the 036 product. No whole-product promotion or F4 decision is made by this statistical comparison."))


if __name__=="__main__":
    print(verify())
