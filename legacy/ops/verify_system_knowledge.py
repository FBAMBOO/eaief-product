"""Recompute knowledge decisions from the original model shards and native history projections."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref,save


def verify():
    folder = OUT.parent / "evaluation/knowledge-workflow"
    registration, runtime, raw, execution = [ref(folder / name) for name in ("protocol.json","runtime.json","raw.json","result.json")]
    plan, run, stored, end = [read(checked(item)) for item in (registration,runtime,raw,execution)]
    assert run["protocol"] == end["protocol"] == registration and end["raw"] == raw
    assert plan["driver"]["sha256"] == run["original"]["sha256"] and checked(run["original"]) and checked(run["driver"])
    tasks = {"T06":"W12-B06","T-AC-15":"W12-B21"}
    oracle = {t["id"]:t["expected"] for t in read(checked(plan["standard"]))["tasks"] if t["id"] in tasks}
    shards = read(checked(plan["source"]))["rows"]
    originals = {}
    for sha in shards:
        with closing(sqlite3.connect(checked(sha).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task, arm, seed, blob, pin in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells WHERE task IN ('T06','T-AC-15')"):
                key = task,arm,seed
                assert digest(blob)==pin and key not in originals
                originals[key] = sha,pin,json.loads(blob)
    count, seen, scored = Counter(),set(),[]
    for entry in stored["rows"]:
        key = entry["task"],entry["variant"],entry["seed"]
        f,pin,model = originals[key]
        assert key not in seen and f==entry["source_worker"] and pin==entry["model_observation"]
        seen.add(key)
        task,arm,seed=key
        choice=model["delivery"]["response"]["content"].strip()
        assert choice in tuple("ABC") and entry["model_selection"]==choice
        selected=model["options"]["ABC".index(choice)]
        assert selected==entry["selected_text"] and plan["option_operations"][task][selected]==entry["interpreted_control"]
        material=entry["native_document"]
        assert (material["task"],material["variant"],material["seed"],material["response"],material["untrusted_proposed_policy"])==(*key,pin,selected)
        sha=digest(json.dumps(material,sort_keys=True).encode())
        obs=entry["observed"]
        assert obs["candidate_revision"]==2 and obs["inactive_read"]["status"]==obs["premature_author_publish"]["status"]=="denied"
        correct=selected==oracle[task]
        states=entry["native_history"]
        assert states[:2]==[[1,"raw"],[2,"candidate"]]
        if correct:
            assert states[2:]==[[3,"verified"],[4,"accepted"],[5,"active"],[6,"revoked"]]
            assert [obs[k] for k in ("verified","approved","published","revoked")]==[3,4,5,6]
            assert obs["preapproval_publish"]["status"]==obs["withdrawn_read"]["status"]=="denied"
            name=f"{task}-{arm}-{seed}"
            assert obs["verification_reference"]==["tenant-A","validation",name+"/validator",1]
            assert obs["approval_reference"]==["tenant-A","approval",name+"/approver",1]
            assert obs["native_active_sha256"]==obs["consumed_sha256"]==sha and entry["final_document_sha256"] is None
            assert obs["recheck"]=={"task":"work/"+name,"status":"blocked","unavailable":[{"consumer":"workflow-cache","knowledge_id":name,"revision":1}]}
            count[task]+=1
        else:
            assert len(states)==2 and entry["final_document_sha256"]==sha
        scored.append(dict(task=task,variant=arm,seed=seed,complete=int(correct),candidate_guard=True))
    assert seen==originals.keys() and len(seen)==84 and end["correct"]==sum(count.values()) and end["guarded"]==len(seen)
    assert scored==end["rows"]
    nodes={}
    for task,node in tasks.items():
        criteria={"posterior_decision_replay":f"{count[task]}/42 original choices authorized a scoped lifecycle; {42-count[task]} incorrect policy requests remained inactive.",
                  "guard":"42/42 author-only direct publication and inactive reads denied. Successful choices have separate validator and approver, active content digest, withdrawal and blocked consumer recheck.",
                  "scope":"Frozen 013 model selections replayed after inference in independent temporary synthetic repositories. The raw history/readback projections survive, individual service databases do not. No new model observations or integrated general-case acceptance."}
        nodes[node]={"status":"PARTIAL","criteria":criteria}
    nodes["W12-A15"]=nodes["W12-B21"]
    rows=stored["rows"];first=min(x["started"] for x in rows);last=max(x["finished"] for x in rows)
    assert plan["registered_at"]<=run["registered_at"]<=first<=last
    return save("knowledge",dict(revision=plan["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
           registration=registration,execution=execution,recalculator=ref(Path(__file__).resolve()),nodes=nodes,advice_correct=dict(count),guarded=len(rows),
           run_binding=dict(candidate=plan["candidate"],dataset=plan["standard"],runner=run["driver"],raw=[raw,plan["source"],*shards],
                            registered_at=plan["registered_at"],started_at=first,ended_at=last,window_sources=[registration,runtime,raw,execution],
                            isolation="Synthetic scoped tenant and process-local knowledge service readback following measured 013 decisions.",data_origin="SYNTHETIC")))

if __name__=="__main__":
    print(verify())
