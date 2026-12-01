"""Bind 14B supply and native measurements to their own subject; recompute the two paired margins."""
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_line_trial_disposition_041 import compare
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/model-14b"
DEST=OUT.parent/"remediation-041/weight-comparison"


def supply():
    desc=ref(AREA/"trial-weight-registration.json")
    registered=read(checked(desc))
    asset=read(checked(registered["asset_review"]))
    receipt=read(checked(registered["source"]))
    shards=[read(checked(s)) for s in receipt["parts"]]
    combined=sha256("".join(s["sha256"] for s in shards).encode("ascii")).hexdigest()
    assert combined==receipt["object_sha256"]==asset["object_sha256"]==registered["assets"]["weights"]
    assert [r["sha256"] for r in asset["shards"]]==[s["sha256"] for s in shards]
    assert sum(s["bytes"] for s in shards)==receipt["bytes"] and all(Path(s["path"]).stat().st_size==s["bytes"] for s in shards)
    assert asset["core_tokenizer_tables_identical"] and asset["chat_template_same"]
    pre=ref(AREA/"matrix-input-compatibility.json")
    matrix=read(checked(pre))
    assert matrix["fresh_14b_model_calls"]==0 and matrix["fresh_14b_native_tokenizer_calls"]==0
    return immutable(DEST/"supply-review.json",dict(program=ref(Path(__file__).resolve()),descriptor=desc,
        asset=registered["asset_review"],receipt=registered["source"],matrix=pre,total_bytes=receipt["bytes"],object_sha256=combined,
        scope="Original 036 package with an independently registered, two-part Qwen2.5-14B-Instruct Q2_K. Static vocabulary and chat template evidence confers no credit for model answers."))


def measured():
    inputs=supply()
    oref=ref(AREA/"original/review.json")
    bref=ref(AREA/"transfer/review.json")
    original,fresh=read(checked(oref)),read(checked(bref))
    probe=ref(AREA/"probe-review.json")
    assert read(checked(probe))["format_pass"]
    assert original["descriptor"]==fresh["descriptor"]==read(checked(inputs))["descriptor"]
    results={}
    for mode in ("fixed","free"):
        previous=original["regimes"][mode]
        a=compare(((r["task"],r["task"],r["seed"],r["arm"],r["correct"]) for r in previous["rows"]),24)
        b=compare(((r["pair"],r["id"],r["seed"],r["arm"],r["actual"]==r["target"])
                   for r in fresh["items"] if r["mode"]==mode),6)
        for summary,bounds in ((a,previous["ci95"]),(b,fresh["comparisons"][mode]["contrasts"]["036_retrieval"]["ci95"])):
            assert all(abs(k/72-v)<1e-12 for k,v in zip((summary["lower_count"],summary["upper_count"]),bounds))
        assert a["full"]==previous["arm_scores"]["D_full"] and a["baseline"]==previous["arm_scores"]["baseline"]
        results[mode]=dict(original=a,fresh=b)
    return immutable(DEST/"native-review.json",dict(program=ref(Path(__file__).resolve()),static=inputs,
        probe=probe,original=oref,fresh=bref,panels=results,
        original_noninferior=all(g["original"]["noninferior"] for g in results.values()),
        fresh_noninferior=all(g["fresh"]["noninferior"] for g in results.values()),
        scope="Each comparison uses the same registered 14B model for both arms. The new blind panel is specific to this model experiment."))


if __name__=="__main__":
    print(supply() if sys.argv[1:]==["supply"] else measured())
