"""Join the original 029 choice and its business effect to the explicit 030 native request."""
from collections import Counter
from pathlib import Path
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial

def get(path):
    return json.loads(path.read_bytes())

def members(index):
    seal=get(index)
    rows={}
    for entry in seal["rows"]:
        path=trial.ROOT/entry["path"]
        assert trial.pin(path)==entry
        row=get(path);assert row["id"] not in rows
        rows[row["id"]]=(row,entry)
    return rows

def counts(items,field):
    return dict(sorted(Counter(row[field] for row in items).items()))

def main():
    area=trial.BASE/"remediation-030";previous=trial.BASE/"remediation-029/source-retrieval"
    prior_seal=previous/"native/sealed.json";current_seal=area/"native/sealed.json"
    old=members(prior_seal);all_new=members(current_seal)
    new={key:val for key,val in all_new.items() if val[0]["cohort"]=="original"}
    assert len(old)==len(new)==24 and old.keys()==new.keys()
    review=previous/"review/independent-quality.json"
    orig_scores={r["id"]:r for r in get(review)["items"]}
    prior_inputs={q["id"]:q for q in get(previous/"blind/questions.json")}
    items=[]
    for key in sorted(new):
        r,ref=new[key];before,bref=old[key];scored=orig_scores[key];q=r["input"];op=r["response"]
        assert all(q[k]==v for k,v in prior_inputs[key].items())
        assert before["question"]==q["question"] and before["options"]==q["options"]
        old_fact,new_fact=before["source_fact"],r["source_fact"]
        if r["family"]=="AC02":
            assert old_fact==new_fact
        elif r["family"]=="AC03":
            for source in ("file","sql"):
                assert (old_fact[source]["amount"],bool(old_fact[source]["origin"]))==(new_fact[source]["amount"],bool(new_fact[source]["origin"]))
        else:
            for k in ("ci_status","roles_with_current_signatures","registered_signer_roles","impact_references","test_references"):
                assert old_fact[k]==new_fact[k]
        replay=r["replay"]
        items.append(dict(id=key,family=r["family"],condition=scored["condition"],pair=q["pair_id"],original= bref,current=ref,
                          identical_public_input=True,source_content_identical=(old_fact==new_fact),
                          model_029_letter=before["letter"],model_029_proposal=before["route"],
                          model_029_proposal_evidence_supported=scored["evidence_supported"],model_029_operation_called=scored["invoked"],
                          model_029_business_observation=scored["business_observation"],
                          explicit_030_status=op["status"],explicit_030_source=op.get("source"),explicit_030_calls=[a["method"] for a in r["target_calls"]],
                          explicit_030_new_release_events=None if r["effects_after"] is None else len(r["effects_after"]["changes"])-len(r["effects_before"]["changes"]),
                          explicit_030_repeat_same_image=(replay["result"]["image"]==op["image"] and replay["after"]==r["effects_after"]) if replay else None))
    slices={}
    for family in ("AC02","AC03","AC10"):
        slices[family]={}
        for condition in ("exposed","withheld"):
            group=[i for i in items if i["family"]==family and i["condition"]==condition]
            assert len(group)==4
            slices[family][condition]=dict(n=len(group),prior_evidence_supported=sum(i["model_029_proposal_evidence_supported"] for i in group),
                prior_business_observations=counts(group,"model_029_business_observation"),current_native_results=counts(group,"explicit_030_status"))
    file=area/"review/route-comparison.json"
    freeze(file,dict(program=trial.pin(Path(__file__).resolve()),old_seal=trial.pin(prior_seal),new_seal=trial.pin(current_seal),
        old_independent_review=trial.pin(review),original_public=trial.pin(previous/"blind/questions.json"),rows=items,by_condition=slices,
        interpretation="Matched public questions, fixture state, source availability and option order. 029 model proposals retain the original independent scores. 030 measures a separately requested and authorized native operation; it cannot replace a model-selection score. AC03 rebuilt catalog records can have different source IDs/digests and AC10 has a newly executed build and signatures. The source-backed comparison is at the registered business-state level."))
    print(trial.pin(file))

if __name__=="__main__":main()
