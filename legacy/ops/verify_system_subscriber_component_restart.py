"""Check sender interruption receipts against the actual final recipient database."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection,finish
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def reconcile():
    base=OUT.parent/"remediation-031"
    folder=base/"subscriber-audit-component/restart-regression/attempt-001"
    e=read(folder/"end.json")
    spec=read(checked(e["registration"]))
    assert spec["candidate"]==e["candidate"] and e["code"]==0
    assert spec["registered_at"]<=e["started_at"]<=e["ended_at"]
    for p in [spec["driver"],e["candidate"],*e["raw"]]:
        checked(p)
    score=read(folder/"results/readback.json")
    inbox=folder/"results/recipient.sqlite"
    assert ref(inbox)["sha256"]==score["receiver_sha256"] and e["candidate"]["sha256"]==score["candidate_sha256"]
    with connection(inbox) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        rows=list(db.execute("SELECT release_seq,version,content_sha256,workbook,recipient,subscription FROM report_delivery ORDER BY release_seq"))
        assert list(db.execute("SELECT recipient FROM inbox_identity"))==[("crash-test-recipient",)]
    physical=[]
    for seq,version,h,body,recipient,sub in rows:
        assert digest(body)==h and body[:4]==b"PK\x03\x04" and (recipient,sub)==("crash-test-recipient","restart")
        physical.append(dict(seq=seq,version=version,sha256=h))
    assert len(physical)==2 and [r["version"] for r in physical]==["v1","v2"]
    before,after=score["events"]
    assert (before["stage"],before["interrupted"]["fault"],before["interrupted"]["exit"])==("initial","precommit",73)
    assert before["before"]==before["after"]==[] and before["retried"]==physical[:1]
    assert (after["stage"],after["interrupted"]["fault"],after["interrupted"]["exit"])==("update","lost_reply",74)
    assert after["before"]==physical[:1] and after["after"]==after["retried"]==physical
    assert all({"plan","actor"}==set(r["interrupted"]["live_parent_authority_calls"]) for r in (before,after))
    return immutable(base/"review/subscriber-component-restart.json",dict(program=ref(Path(__file__).resolve()),
        candidate=e["candidate"],registration=e["registration"],execution=ref(folder/"end.json"),precommit_visible=0,
        precommit_after_retry=1,committed_before_lost_reply=2,after_lost_reply_retry=2,physical=physical))


def verify():
    proof=reconcile()
    r=read(checked(proof))
    reg,end=r["registration"],r["execution"]
    e=read(checked(end))
    return finish("subscriber-component-restart",Path(__file__).resolve(),reg,end,
                  [("W08-T03","PARTIAL","Precommit process exit left no workbook. A lost reply after commit retained both releases. An ordinary retry preserved exactly one physical workbook per release.",proof)],
                  reg,[proof,*e["raw"]],e["started_at"],e["ended_at"],[reg,end],
                  "Sealed subscriber-audit component, real sender subprocess with a separate isolated receiver.")


if __name__=="__main__":
    print(reconcile())
    print(verify())
