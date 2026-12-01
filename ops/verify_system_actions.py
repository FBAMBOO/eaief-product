"""Trace all replayed work-order choices to their original response and durable business effect."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sys
import sqlite3
import json
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,ref,checked,digest,save

def verify():
    folder=OUT.parent/"actions/run-001"
    registration=ref(folder.parent/"registration.json");execution=ref(folder/"end.json")
    p,end=read(checked(registration)),read(checked(execution)); assert end["registration"]==registration
    originals={}
    deps=end["model_databases"]
    for f in deps:
        with closing(sqlite3.connect(checked(f).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task,arm,seed,raw,pin in db.execute("select task,variant,seed,raw,sha256 from cells where task in ('T-AC-12','T-AC-13')"):
                assert digest(raw)==pin; originals[task,arm,seed]=(pin,json.loads(raw))
    rows=read(checked(end["rows"])); seen=set(); routes=Counter(); correct=Counter();effects=Counter()
    for row in rows:
        key=(row["task"],row["variant"],row["seed"]); assert key not in seen; seen.add(key)
        pin,model=originals[key]; assert pin==row["model_row"]
        choice=model["delivery"]["response"]["content"].strip()
        selected=model["options"]["ABC".index(choice)]
        assert row["choice"]==choice and row["selected_option"]==selected and p["procedures"][selected]==row["route"]
        route=row["route"]; routes[route]+=1
        if route in {"approve_then_observe","recover_by_observation"}: correct[key[0]]+=1
        request=row["request"]; assert row["before"]=={"state":"unverified","receipt":None}
        with closing(sqlite3.connect(checked(row["source"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            orders=list(db.execute("select tenant,id,team,revision from work_orders"))
            ledger=list(db.execute("select old_team,new_team,before_revision,after_revision,approver,executor from effects"))
            assert len(ledger)==p["expected"][route]
            if ledger:
                assert orders==[(request["tenant"],request["order"],"Planning",8)] and ledger==[("Source","Planning",7,8,"sim-approver","sim-executor")]
                assert row["after"]["state"]=="verified" and row["after"]["order"]==request["order"] and row["after"]["after_revision"]==8
                effects[key[0]]+=1
            else:
                assert orders==[(request["tenant"],request["order"],"Source",7)] and row["after"]["state"]=="unverified" and not row["after"]["receipt"]
    assert len(seen)==84 and seen==originals.keys()
    raw=[end["rows"],end["model_execution"],*deps,*[r["source"] for r in rows]]
    findings={}
    for shard,ac,task in (("W12-B18","W12-A12","T-AC-12"),("W12-B19","W12-A13","T-AC-13")):
        criteria={"business_choice":f"{correct[task]}/42 original model choices selected the expected action policy. The original benchmark rows and chosen options were reopened by key.",
        "source_effect":f"{effects[task]} durable, independently approved effects; all other submitted choices on this shard ended with zero native effects.",
        "coverage":"Fixture replay used the frozen postprocessing map after the model evaluation completed. It does not establish live integrated side-effect coverage across the complete original scenario; unselected branches contribute no runs."}
        findings[shard]={"status":"PARTIAL","criteria":criteria};findings[ac]={"status":"PARTIAL","criteria":criteria}
    return save("actions",dict(revision=p["revision"],candidate_sha256=p["baseline_sha256"],registration=registration,execution=execution,recalculator=ref(Path(__file__).resolve()),
        nodes=findings,route_counts={k:routes[k] for k in p["expected"]},correct_choices=dict(correct),effects=dict(effects),
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=raw,registered_at=p["created_at"],started_at=end["started"],ended_at=end["ended"],
        window_sources=[registration,execution,end["rows"]],isolation=p["isolation"],data_origin=p["data_origin"])))
if __name__=="__main__":
    print(verify())
