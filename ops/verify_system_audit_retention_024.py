"""Independently validate source-marker deletion, signatures, legacy migration and cold restoration."""
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile
import json,sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save
from verify_system_reuse import digest

def verify():
    base=OUT.parent/"release-024/audit-retention/run-001";reg,end=ref(base/"protocol.json"),ref(base/"execution.json")
    p,e=read(checked(reg)),read(checked(end));assert e["registration"]==reg and e["candidate"]==p["candidate"] and all(x==0 for x in e["exit_codes"].values())
    assert p["registered_at"]<=e["started_at"]<=e["ended_at"] and all(checked(k) for k in e["raw"])
    d=read(base/"raw/native.json");proof=ref(base/"raw/native.json");dump=base/"raw/before-deletion.synthetic.pgdump"
    assert dump.read_bytes()[:5]==b"PGDMP" and ref(dump)["sha256"]==d["dump_sha256"]
    checks=read(base/"raw/checks.json");assert len({c["label"] for c in checks})==len(checks)==44 and all(c["actual"]==c["expected"] for c in checks)
    snapshots={name:{r[0]:r[1:] for r in rows} for name,rows in d["observations"].items()};records={"legacy","new","pending","current","json-null","unbound"}
    assert all(set(rows)==records for rows in snapshots.values());prior=snapshots["before_dump"]
    assert not any(r[1] for r in prior.values()) and snapshots["restored_before_sweep"]==prior
    assert d["positive_digest"]==prior["current"][0] and d["legacy_digest"]==prior["legacy"][0]
    assert prior["unbound"][2] is None and prior["current"][2] and prior["json-null"][2]
    receipt_key=Ed25519PublicKey.from_public_bytes(bytes.fromhex(d["receiver_key"]));observed={}
    for entry in d["receipts"]:
        event=entry["event_id"];assert event not in observed;observed[event]=entry["sig"]
        material=json.dumps(dict(tenant=entry["tenant"],event_id=event,digest=prior[event][0]),sort_keys=True,separators=(",",":")).encode("ascii")
        receipt_key.verify(bytes.fromhex(entry["sig"]),material)
    assert set(observed)=={"legacy","new","pending"}
    for phase,want in (("after_disposal",{"legacy","new","pending"}),("restored_after_sweep",{"new"})):
        after=snapshots[phase];assert {k for k,r in after.items() if r[1]}==want
        for k,r in after.items():
            assert r[0]==prior[k][0] and r[2]==prior[k][2]
            if k in want:
                assert datetime.fromisoformat(r[2])<=datetime.fromisoformat(r[3]) and r[4]=="acknowledged" and r[5]==observed[k]
            else:assert r[3] is None
    original=[json.loads(line) for line in (base/"original-audit/checks.jsonl").read_bytes().splitlines()]
    workflows=read(base/"short-workflow/checks.json")
    assert len(original)==27 and len(workflows)==46 and all(x["actual"]==x["expected"] for x in [*original,*workflows])
    old=OUT.parent/"release-020/audit-expiry/run-001/native.json";historic=read(old);assert historic["result"]=="NOT_IMPLEMENTED" and not historic["retention_module_present"]
    with ZipFile(checked(p["candidate"])) as archive:
        sql=archive.read("src/eaief/audit/001_transactional_events.sql").decode();code=archive.read("src/eaief/audit/retention.py").decode()
        assert "UPDATE eaief_audit.marker SET body=NULL,payload_deleted_at=clock_timestamp()" in sql and "REVOKE ALL ON FUNCTION eaief_audit.dispose_marker(name,text,text,text) FROM PUBLIC" in sql
        assert "TO eaief_audit_retention" in sql and "pg_advisory_xact_lock" in code and "with connection.transaction()" in code
    graph={r["id"]:r for r in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    classify(nodes,graph,"W12-F32","PARTIAL","Six persisted rows in each of four native captures retained the same original digest. Three expired, independently acknowledged payloads were physically cleared; one reloaded backup row was cleared after recovery. Unconfigured, unexpired and unreachable records retained their individual outcomes. Three Ed25519 receiver receipts verified independently. All 44 marker checks, 27 transaction checks and 46 workflow checks matched, covering migration, concurrent disposal, a real rollback, faults and pg_dump restoration. Combined channel, role and fallback evidence is assessed separately.",proof)
    return save("audit-retention-024",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=p["test"],runner=p["runner"],raw=[*e["raw"],ref(old)],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Isolated local PostgreSQL, distinct ordinary source and retention roles, separate signing receiver and restored database.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
