"""Read retention, publication and restricted receipt evidence independently from both native source stores."""
from hashlib import sha256
from datetime import datetime
from pathlib import Path
import json,sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,read,checked,ref,connection,save
from verify_system_acceptance_common import classify
from verify_system_audit_retention_024 import verify as retention

def wire(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
def verify():
    first=retention();ret=read(checked(first));root=OUT.parent/"release-024";base=root/"audit-publication/run-001";ex=ref(base/"execution.json");end=read(checked(ex));p=read(checked(end["registration"]));candidate=ret["run_binding"]["candidate"]
    assert p["candidate"]==end["candidate"]==candidate==read(root/"impact.json")["candidate"] and set(end["states"].values())=={"OBSERVED"} and len(end["states"])==6
    raw=list(ret["run_binding"]["raw"])+[first,ex,end["registration"]]
    for name in end["states"]:
        path=base/name/"end.json";res=read(path)
        assert res["candidate"]==candidate and res["registration"]==end["registration"]
        raw.extend([ref(path),*(res.get("raw",res.get("files",[])))])
    a=read(base/"audit/raw/native.json");assert a["returned_on_storage_fault"]=="unavailable" and a["after_fault"]==a["before"] and a["before"]["effects"]==a["before"]["audit"]==[]
    assert a["restored"]==a["after_repeat"];req=a["signed_request"];grant=a["signed_grant"];request_hash=sha256(wire(req)).hexdigest();grant_hash=sha256(wire(grant)).hexdigest()
    assert grant["request"]==request_hash and len(set(a["public_keys"].values()))==3 and req["subject"]==grant["subject"]=="requester" and grant["delegate"]=="executor"
    for row,obj in zip(a["signed_receipts"],(req,grant,dict(request=request_hash,approval=grant_hash)),strict=True):
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(a["public_keys"][row["role"]])).verify(bytes.fromhex(row["signature"]),wire(obj))
    for name in ("source.sqlite","restored.sqlite"):
        with connection(base/"audit/raw"/name) as db:
            effects=db.execute("select operation,target,request_sha256,approval_sha256,quantity from approval_effect").fetchall()
            audit=db.execute("select operation,request_sha256,approval_sha256,outcome from approval_audit order by seq").fetchall()
            assert list(map(list,effects))==a["restored"]["effects"] and len(effects)==1
            assert list(map(list,audit))==a["restored"]["audit"] and [r[-1] for r in audit]==["committed","already-committed"]
    tests=read(base/"draft/raw/checks.json");assert len(tests)==29 and all(x["actual"]==x["expected"] for x in tests)
    history=read(base/"formal/raw/observations.json");report=read(base/"formal/published-reader.json")
    assert len(history)==21 and all(r["observed"] for r in history) and report["restored_complete"] and len(report["origins"])==12
    with connection(checked(report["archive"])) as db:
        doc,sig,key=db.execute("select p.document,p.signature,a.public_key from trace_policy p join trace_authority a using(tenant,task)").fetchone()
        Ed25519PublicKey.from_public_bytes(key).verify(sig,doc);assert len(json.loads(doc)["origins"])==12 and sha256(doc).hexdigest()==report["policy_sha256"]
    k=read(base/"knowledge/raw/checks.json");assert len(k)==333 and all(r.get("actual",r.get("observed"))==r["expected"] for r in k)
    rev=read(base/"knowledge-revisions/raw.json");act=[r for r in rev["final_history"] if r["state"]=="active"]
    assert len(act)==1 and act[0]["actor"]=="publisher" and rev["cache_after"]==0 and all(rev["checks"].values())
    purpose=read(base/"purpose-restore/native.json");assert purpose["physical_rows"]==purpose["restored"]==0 and len(purpose["refusals"])>=3
    legacy=OUT.parent/"release-021/legacy-audit-restore/run-001";close=ref(legacy/"execution.json");le=read(checked(close));lr=read(checked(le["registration"]));legacy_raw=ref(legacy/"native.json");snap=read(checked(legacy_raw));assert le["candidate"]==read(OUT/"installed-reference-021.json")["candidate"] and le["exit"]==0
    from verify_system_installed import inventory
    members,_=inventory(le["candidate"])
    keys={k:h for k,h in members.items() if k.startswith(("src/eaief/audit/","src/eaief/workflow/","src/eaief/registry/"))}
    for generation in ("022","023","024"):
        items,_=inventory(read(OUT.parent/("release-"+generation)/"impact.json")["candidate"])
        assert all(items.get(k)==h for k,h in keys.items())
    checked(lr["runner"] if "runner" in lr else lr["driver"])
    v=snap["states"];policy=read(checked(snap["policy"]));start=v["native_restored_on_quarantine"];finish=v["final_native"];reopen=v["reopened_public_source"]
    assert not v["ordinary_connect_before_upgrade"] and v["native_deadline_initially_unbound"]==[True,True] and start[1:]==finish[1:] and start[0] and finish[0]
    assert policy["digest"]==start[1]==reopen["digest"] and snap["receiver_rows"]==1 and reopen["state"]=="deleted" and reopen["payload"] is None
    assert datetime.fromisoformat(reopen["expires_at"])<=datetime.fromisoformat(reopen["deleted_at"])
    message=dict(tenant=policy["tenant"],event_id=policy["event"],digest=policy["digest"])
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(snap["public_key"])).verify(bytes.fromhex(start[3]),wire(message))
    raw+=[close,le["registration"],*le["raw"]];assert all(checked(f) for f in raw)
    graph={v["id"]:v for v in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    finding="On 024 a real unavailable audit store prevented a source effect. Three independent native role signatures bound the request, grant and execution. The store and restored SQLite each retained a single effect and two minimal outcomes. Draft checks, separately signed formal output with 12 origins, and 333 knowledge controls verified channel-specific access and release roles. Source authorization, withdrawn content and old caches were tested. Expiration and disposal now preserve signatures: three terminal payloads cleared in the new store, the original 021 migration of an authentic pre-upgrade backup through byte-identical source, storage schema and workflow code stayed isolated through migration, and post-restore source access returned deleted with exactly one independent receipt. Retention audit SQL and role grants were independently checked."
    classify(nodes,graph,"W12-F32","PASS",finding,legacy_raw)
    return save("publication-audit-024",dict(revision=p["revision"],candidate_sha256=ret["candidate_sha256"],registration=ret["registration"],execution=ex,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=candidate,dataset=ret["run_binding"]["dataset"],runner=ret["run_binding"]["runner"],raw=raw,registered_at=ret["run_binding"]["registered_at"],started_at=ret["run_binding"]["started_at"],ended_at=max(le["ended_at"],end["ended_at"]),window_sources=[*ret["run_binding"]["window_sources"],ex,end["registration"],close,le["registration"]],isolation=p.get("isolation","Isolated local roles, synthetic source databases, independent receipts and quarantined pg_restore."),data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
