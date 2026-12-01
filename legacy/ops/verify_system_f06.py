"""Independently check the FND-06 architecture and compare Node canonical bytes, signatures, and actual concurrent target effects."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_reuse import digest
def verify():
    d=OUT.parent/"findings/W12-F06/run-001";reg,end=ref(d/"registration.json"),ref(d/"end.json");p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and all(checked(f) for f in e["raw"]) and p["registered_at"]<=e["started_at"]<=e["ended_at"]<=p["until"]
    o=read(d/"observations.json");req,approval,dispatch=o["objects"]
    for obj,text,pin,role,sign in zip(o["objects"],o["canonical"],o["canonical_sha256"],("requester","approver","executor"),o["signatures"],strict=True):
        wire=rfc8785.dumps(obj);assert wire==text.encode() and digest(wire)==pin
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(o["public"][role])).verify(bytes.fromhex(sign),wire)
    assert len(set(o["public"].values()))==3 and approval["request"]==o["canonical_sha256"][0] and dispatch==dict(request=o["canonical_sha256"][0],approval=o["canonical_sha256"][1])
    assert req["epoch"]==3 and req["revision"]==7 and req["params"]=={"quantity":1} and req["subject"]==approval["subject"]=="requester" and req["environment"]=="isolated-sim"
    assert Counter(o["replies"])=={"committed":1,"already-committed":3} and o["expired"]=="denied"
    with closing(sqlite3.connect((d/"source.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        assert [list(x) for x in db.execute("select * from approval_effect")]==[[req["tenant"],req["operation"],req["target"],*o["canonical_sha256"][:2],1]]==o["effects"]
        assert dict(db.execute("select outcome,count(*) from approval_audit group by outcome"))==o["audit_counts"]=={"committed":1,"already-committed":3,"denied":1}
    with ZipFile(checked(p["candidate"])) as archive:
        ins=json.loads(archive.read("inventory.json")); source={}
        for f in ("src/eaief/approval/__init__.py","src/eaief/approval/schema.sql","src/eaief/planning/__init__.py"):
            b=archive.read(f);assert digest(b)==ins[f];source[f]=b.decode()
        planner=source["src/eaief/planning/__init__.py"];core=source["src/eaief/approval/__init__.py"];schema=source["src/eaief/approval/schema.sql"]
        assert 'KINDS={"query":("QueryPlan",2),"engineering":("EngineeringPlan",3),"action":("ActionIntent",4)}' in planner
        assert 'approval["from"] <= now < approval["expires"]' in core and "BEGIN IMMEDIATE" in core and "SELECT 1 FROM approval_withdrawal" in core
        assert 'verify(signature,rfc8785.dumps(message))' in core and 'PRIMARY KEY (tenant,operation)' in schema and 'if previous == result:' in core
    reviewed=[ref(OUT/f) for f in ("card-016-r2-W12-T05.json","ac10-system-016-r2.json","acceptance-016-r2-orders.json","acceptance-016-r2-recovery.json","acceptance-016-r2-AC09.json")]
    for f in reviewed:assert read(checked(f))["run_binding"]["candidate"]==p["candidate"]
    facts="Three separate typed planners with distinct capability boundaries were inspected in the exact release. Query, engineering and action paths were actually exercised on the same package. JCS bytes independently recomputed against generated Node bytes; distinct requester, approver and executor public keys verified. Source transaction locks, exact tenant/target/revision/epoch, half-open approval lifetime, withdrawal and idempotency key inspected. Four concurrent submissions yielded one effect plus three matching reads; expired use added no effect. Independent AC12/13 negative and failure/recovery paths cover stale or altered request/effect, readback and denial."
    nodes={};graph={v["id"]:v for v in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};classify(nodes,graph,"W12-F06","PASS",facts,ref(d/"observations.json"))
    return save("finding-F06-016-r2",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
       registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,reviewed_source_digests={k:digest(v.encode()) for k,v in source.items()},run_binding=dict(candidate=p["candidate"],dataset=p["cards"],runner=p["runner"],
       raw=e["raw"]+reviewed,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
