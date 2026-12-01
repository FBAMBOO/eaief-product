"""Check the multi-hop source graph, observed witnesses and separate supported/counterevidence judgments."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,connection,save,classify
from verify_system_reuse import digest

def verify():
    d=OUT.parent/"acceptance/evidence-roots/run-001";reg,end=ref(d/"registration.json"),ref(d/"end.json");p,e=read(checked(reg)),read(checked(end));proof=ref(d/"native.json");a=read(checked(proof))
    original,copy,retold=[a[k] for k in ("original","copy","retelling")];record={}
    for name,pin,body,*tail in a["source_records"]:
        assert digest(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())==pin
        record[name]=(pin,body)
    assert set(record)=={"file","sql","api"} and record["sql"][1]["value"]["origin"]==original and record["api"][1]["value"]["origin"]==copy
    assert [x["sha256"] for x in (original,copy,retold)]==[record[n][0] for n in ("file","sql","api")]
    witnesses={x["sha256"] for x in a["before"]["witnesses"]};assert a["before"]["roots"]==[original["sha256"]] and witnesses=={original["sha256"],copy["sha256"]}
    assert a["withdrawn"]["roots"]==[] and not a["withdrawn"]["published"] and a["reopened_after_withdrawal"]
    positive,negative=[a["certificates"][k]["certificate"] for k in ("baseline","counter")]
    assert positive["outcome"]=="supported" and len(positive["premise_refs"])==3 and positive["scope"]["purpose"]=="analysis" and not positive["counterevidence_refs"]
    assert negative["outcome"]!="supported" and len(negative["counterevidence_refs"])>=1 and negative["method_version"]==positive["method_version"]
    assert set(a["source_tables"])==set(a["roots"])=={"work_fact","time_fact","employee_dim"}
    g={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    note="Three physically recorded source assertions form file→SQL→API; both derivation pointers match their source bytes. Exactly one origin root survived; withdrawing it removed all eligible evidence. The two-hop API retelling was absent from the returned witnesses. Thus independent corroboration was not inflated, but acceptance of authorized multi-hop derivation remains unproved. Two different authorized reasoning certificates distinguish the supported calculation from its counterevidence."
    classify(nodes,g,"W12-F11","PARTIAL",note,proof)
    return save("evidence-roots-018",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,physical_sources=3,witnesses_returned=2,independent_roots=1,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=e["raw"],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
