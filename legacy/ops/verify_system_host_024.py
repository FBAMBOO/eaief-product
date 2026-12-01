"""Read actual SDK, MCP, hook and sidecar projections, revoked sessions, and the two-principal recipient ledger."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save
from verify_system_platform import hosts

def verify():
    folder=OUT.parent/"acceptance/host-r2/run-002";end=ref(folder/"end.json");e=read(checked(end));reg=e["registration"];p=read(checked(reg))
    api=OUT.parent/"retests"/p["candidate"]["sha256"][:16]/"W11-T03/attempt-002";prec=ref(api/"end.json")
    apireg=ref(api/"registration.json");apiplan=read(checked(apireg));apiexec=read(checked(prec))
    assert min(p["registered_at"],apiplan["created_at"])==apiplan["created_at"]
    assert hosts(api) and p["candidate"]==read(api/"registration.json")["inputs"]["candidate"]==read(OUT/"installed-reference-024.json")["candidate"]
    assert p["registered_at"]<=e["started_at"]<=e["ended_at"] and e["registration"]==reg
    probes=read(folder/"native/checks.json");assert len(probes)==43 and all(c["expected"]==c["observed"] and c["passed"] for c in probes)
    seen={c["test"]:c["observed"] for c in probes};assert seen["disconnected old MCP token cannot resume"]==[403,403] and seen["real MCP checkpoint"]==[200,{"checkpoint_revision":5}]
    assert seen["new receiver generation requires a fresh handoff probe"]=="unmeasured"
    paths=read(folder/"host-paths.json");side=paths["sidecar"]
    assert side["pid"]!=paths["parent_pid"] and side["capabilities"]["body"]["mode"]=="C1" and side["capabilities"]["body"]["usage"]=="unobservable"
    assert paths["host_commits"]==[["reviewed"],["completed"]] and len(paths["hook"])==1
    for obs in (paths["hook"][0],paths["direct"],side["observation"]):assert obs=={"code":200,"body":{"status":"observed","projection":{"checkpoint_revision":5}}}
    cells=read(api/"native/cells.json");origin=read(api/"native/checks.json")
    checked_rows={c["case"]:c["observed"] for c in origin}
    for index,c in enumerate(cells):
        tag=c["shape"]+"/"+c["control"]+" "
        assert checked_rows[tag+"peer minimal checkpoint"]==checked_rows[tag+"sender limited projection"]==checked_rows[tag+"fresh session resumes authoritative checkpoint"]=={"checkpoint_revision":5}
        assert checked_rows[tag+"routed operation bounded C2"]=="C2" and checked_rows[tag+"peer renewal cannot inherit its prior probe"]=="C0"
        assert checked_rows[tag+"revoked session cannot resume"] and checked_rows[tag+"no early source effect"]==index and checked_rows[tag+"no global C3"] is False
    with closing(sqlite3.connect((api/"native/receiver.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        received=list(db.execute("select id,bytes,peer from receive"))
    assert {v[0] for v in received}=={c["source_receipt"] for c in cells} and all(json.loads(v[1])=={"approved_value":5,"delivery_id":v[0]} and v[2] for v in received)
    facts={"P":"Four actual local reference paths: direct SDK, official MCP, postcommit hook and separate sidecar process. Only the scoped checkpoint and eligible tool projection reached the peer. Limited interception C1 keeps usage unknown and unauthorized effects were refused.",
           "N":"Undelegated extra fields, unsupported tools and expired session refused. Actual C0 after missed/renewed probe, C1 for the isolated limited adapter and C2 for an observed routed operation. Scoped peer received no inherited release.",
           "R":"Old MCP token could not resume in either direction (403). Fresh/pruned generation recovered only checkpoint revision 5; former probe not inherited, unobservable metering is explicit. 12 matching native recipient records had no extra fields."}
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for suffix,finding in facts.items():classify(nodes,graph,"SYS-T-AC14-"+suffix,"PASS",finding,ref(folder/"native/checks.json"))
    for k in ("W12-A14","SIGN-AC14"):classify(nodes,graph,k,"PASS"," ".join(facts.values())+" Applies to these reference implementations.",end)
    return save("ac14-system-024",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
       registration=apireg,execution=prec,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=p["cards"],runner=p["runner"],
       raw=e["raw"]+[prec,reg,end,ref(api/"native/checks.json"),ref(api/"native/cells.json"),ref(api/"native/receiver.sqlite")],registered_at=apiplan["created_at"],started_at=min(e["started_at"],apiexec["started_at"]),ended_at=max(e["ended_at"],apiexec["ended_at"]),window_sources=[reg,end,apireg,prec],isolation="024 reference host with independent local MCP SDK, worker and SQLite.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
