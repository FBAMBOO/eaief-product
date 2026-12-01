"""Reopen the successful 033 recovery window and bind both validated native 033 subflows."""
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection,finish
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable
from verify_system_subscriber_integration_033 import AREA,BASE,open_run,ordinary


def reconcile():
    api=ordinary()
    folder=AREA/"restart-correction/attempt-002"
    e,s=open_run(folder)
    assert e["code"]==0 and read(checked(api))["candidate"]==e["candidate"]
    for p in [s["fixture"],s["restart_driver"],s["failed_subprocess"],s["original"],s["prior_failed"],s["prior_restart_driver"],s["required_dispatch"]]:
        checked(p)
    failed=read(checked(s["prior_failed"]))
    assert failed["code"] and failed["candidate"]==e["candidate"]
    with ZipFile(checked(e["candidate"])) as archive:
        import json
        pointer="evidence/admission/project-development/dispatch/current.json"
        required=json.loads(archive.read(pointer))["dispatch"]
        assert s["required_dispatch"]["path"]==str(Path(pointer).parent/required["path"]).replace("\\","/")
        assert s["required_dispatch"]["sha256"]==required["sha256"]
    raw=read(folder/"results/readback.json")
    assert raw["candidate_sha256"]==e["candidate"]["sha256"]
    inbox=folder/"results/recipient.sqlite"
    assert ref(inbox)["sha256"]==raw["receiver_sha256"]
    with connection(inbox) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert db.execute("SELECT recipient FROM inbox_identity").fetchall()==[("crash-test-recipient",)]
        rows=db.execute("SELECT release_seq,version,content_sha256,workbook,recipient,subscription FROM report_delivery ORDER BY release_seq").fetchall()
    physical=[]
    for seq,v,h,body,to,key in rows:
        assert body[:4]==b"PK\x03\x04" and digest(body)==h and (to,key)==("crash-test-recipient","restart")
        physical.append(dict(seq=seq,version=v,sha256=h))
    assert [r["version"] for r in physical]==["v1","v2"]
    a,b=raw["events"]
    assert a["stage"]=="initial" and a["interrupted"]["exit"]==73 and a["interrupted"]["fault"]=="precommit"
    assert a["before"]==a["after"]==[] and a["retried"]==physical[:1]
    assert b["stage"]=="update" and b["interrupted"]["exit"]==74 and b["interrupted"]["fault"]=="lost_reply"
    assert b["before"]==physical[:1] and b["after"]==b["retried"]==physical
    assert all(set(v["interrupted"]["live_parent_authority_calls"])=={"plan","actor"} for v in (a,b))
    return immutable(BASE/"review/subscriber-integration.json",dict(candidate=e["candidate"],program=ref(Path(__file__).resolve()),
        ordinary=api,registration=e["registration"],execution=ref(folder/"end.json"),prior_harness_failures=[s["failed_subprocess"],s["prior_failed"]],
        supplied_test_asset=s["required_dispatch"],precommit_visible=0,precommit_after_retry=1,committed_before_lost_reply=2,
        after_lost_reply_retry=2,physical=physical))


def verify():
    proof=reconcile()
    r=read(checked(proof));reg,end=r["registration"],r["execution"];e=read(checked(end));s=read(checked(reg))
    return finish("subscriber-033-restart",Path(__file__).resolve(),reg,end,
                  [("W08-T03","PARTIAL","The 033 native sender was interrupted before commit and after a committed delivery lost its reply. The reopened inbox contained exactly one workbook per release after ordinary retry.",proof)],
                  reg,[proof,r["ordinary"],s["fixture"],s["failed_subprocess"],s["prior_failed"],s["required_dispatch"],*e["raw"]],
                  e["started_at"],e["ended_at"],[reg,end],"Sealed integrated 033, two sender process terminations and independent receiver database; hash-pinned external test fixtures.")


if __name__=="__main__":
    print(reconcile())
    print(verify())
