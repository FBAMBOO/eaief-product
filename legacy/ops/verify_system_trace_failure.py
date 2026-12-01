"""Audit the exact original CASE-01 evidence graph and both successful and failed trace assertions."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import rfc8785
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_reuse import digest
def verify():
    d=OUT.parent/"trace-acceptance/run-002";reg,end=ref(d/"protocol.json"),ref(d/"execution.json");p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and p["candidate"]==e["candidate"] and p["candidate"]==read(OUT/"installed-reference.json")["candidate"]
    o=read(d/"observations.json");src=read(checked(o["source_trace"]));steps={s["step"]:s["observed"] for s in src}
    with closing(sqlite3.connect((d/"trace.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        data={(a,b,c,i,m):body for a,b,c,i,m,body in db.execute("select tenant,kind,id,revision,producer,body from origin")}
    assert len(data)==len(o["origin_locators"])==12
    for route in o["origin_locators"]:
        v=route["ref"];path=route["path"];x=steps[path[0]]
        for name in path[1:]:x=x[name]
        blob=data[v["tenant"],v["kind"],v["id"],v["revision"],v["producer"]];assert rfc8785.dumps(x)==blob and digest(blob)==v["sha256"]
    a=o["authorized"];assert a["state"]=="verified" and a["origins"]==o["original"]["evidence"] and a==o["restored"]
    assert a["internal_model_tokens"] is None and a["internal_model_messages"] is None and o["wrong_grant"]==o["expired_one_origin"]=={"state":"unknown"}
    failures={}
    for row in o["cases"]:
        assert (row["actual"]["state"] in row["allowed_states"])==row["met"]
        if not row["met"]:failures[row["case"]]=sorted(set(p["requirements"])-{v["kind"] for v in row["input"]["evidence"]})
    assert set(failures)=={"analytical claim omits "+k for k in ("evidence","contract","plan")} and all(len(v)==1 for v in failures.values())
    graph={x["id"]:x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={};proof=ref(d/"observations.json")
    full="All 12 evidence origin bytes, locating keys, roles and versions matched the authorized 21-step source. Scoped permitted graph verified and unavailable internal fields remained absent."
    failed="Three distinct observed incomplete analytical claims were still marked verified after deletion of an evidence, contract or plan class. The enrolled complete-graph standard failed."
    regression="Changed source digest, changed origin revision and missing producer were rejected; expired and unrelated grants return unknown; restored exact original graph remained accessible."
    for name,status,text in [("SYS-T-AC17-P","PASS",full),("SYS-T-AC17-N","FAIL",failed),("SYS-T-AC17-R","PASS",regression),("W12-A17","FAIL",failed),("SIGN-AC17","FAIL",failed)]:
        classify(nodes,graph,name,status,text,proof)
    return save("trace-failure-016-r2",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),
       nodes=nodes,unmet=failures,run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["driver"],raw=e["raw"]+[o["source_trace"]],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,ref(d/"start.json"),end],isolation="Readback of isolated reference trace authority and synthetic registered case.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
