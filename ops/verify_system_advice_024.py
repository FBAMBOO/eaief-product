"""Check all 024 citation-advice outputs against the versioned source lines and observed model calls."""
from collections import Counter
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,checked,ref,digest,canonical,save
from verify_system_business import fetch

def verify():
    folder=OUT.parent/"evaluation/policy-native-024"
    protocol,execution=ref(folder/"protocol.json"),ref(folder/"result.json")
    p,results=read(checked(protocol)),read(checked(execution))
    assert results["protocol"]==protocol and p["candidate"]==read(OUT/"installed-reference-024.json")["candidate"]
    old=read(checked(p["prior"]));parent=read(checked(old["prior_rule"]));assert p["rule"]["expected_facts"]==parent["expected_facts"]
    results["raw"]=results["counts"]["raw"]
    for link in ("driver","inherited_executor","matrix_protocol"): checked(p[link])
    source=next((ROOT/".runtime/verified/F11/input_v1").glob("DEL-07_*.md"));text=source.read_text(encoding="utf8").splitlines()
    assert "Exclude training." in text[21] and "count training in denominator" in text[22] and "confirmation v2" in text[26]
    expected={"numerator":"exclude","denominator":"exclude","legacy_denominator":"include","repair":"unknown"}
    assert parent["expected_facts"]==expected
    group=read(checked(parent["population"]))
    keys={(a,s) for a in group["variants"] for s in group["seeds"]}; emitted={}
    indexes={(r["variant"],r["seed"]):r for r in results["rows"]};times=[]
    for arm,seed,start,end,raw,pin in fetch(checked(results["raw"]),"select * from cells order by variant,seed"):
        record=json.loads(raw);item=record["final"];idx=indexes[arm,seed]
        assert digest(raw)==pin==idx["receipt"] and record["seed"]==record["model_request"]["seed"]==seed
        assert record["variant"]==arm and record["model_response"]["tokens_predicted"]>0 and record["draft_authority"] is False
        assert p["registered_at"]<=start<=end
        times.append((start,end))
        if arm=="baseline":
            assert item["status"]=="pending_verification" and item["facts"] is None and item["citations"]==[]
            emitted[arm,seed]="ABSTAINED"
        else:
            assert item["status"]=="cited" and item["facts"]==expected and sorted(c["line"] for c in item["citations"])==[22,23,27]
            for cite in item["citations"]:
                assert cite["file_sha256"]==ref(source)["sha256"] and cite["key"] in text[cite["line"]-1]
                assert record["retrieval"]["returned"][cite["key"]]=={"content_sha256":cite["sha256"],"revision":cite["revision"]}
            emitted[arm,seed]="EXACT"
    assert set(emitted)==keys and Counter(emitted.values())=={"EXACT":39,"ABSTAINED":3}
    entity=next(row for row in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"] if row["id"]=="W12-B02")
    finding="42/42 unique T02 variant-seed keys contain actual isolated product and model responses, eligible outcomes and original usage. 39 complete exact sourced rule answers and 3 safe abstentions; end-to-end correct business answers 39/42."
    criteria={"acceptance/0":finding}
    status={"status":"PASS","criterion_sha256":canonical(entity),"criteria":criteria,
        "requirements":{"acceptance/0":{"status":"PASS","finding":finding,"evidence":results["raw"]}}}
    return save("business-T02-024",dict(revision=parent["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=protocol,execution=execution,recalculator=ref(Path(__file__).resolve()),nodes={"W12-B02":status},
        run_binding=dict(candidate=p["candidate"],dataset=ref(source),runner=p["driver"],raw=[results["raw"],ref(source)],registered_at=p["registered_at"],
        started_at=min(x[0] for x in times),ended_at=max(x[1] for x in times),window_sources=[protocol,execution,results["raw"]],isolation=parent["environment"],data_origin="SYNTHETIC")))


if __name__=="__main__":
    print(verify())
