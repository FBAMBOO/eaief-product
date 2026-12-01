"""Reconcile independently stored receiver receipts with two genuine client SDKs and Core audit."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from verify_system_observed import finish
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-037/node-work/mcp-interop/retry-001"


def verify():
    end=ref(RUN/"end.json")
    result=read(checked(end))
    reg=result["registration"]
    plan=read(checked(reg))
    checked(plan["typescript"])
    checked(plan["external_test_client"])
    checked(plan["session_driver"])
    assert read(checked(plan["initial"]))["candidate"]==plan["candidate"]
    for pin in result["raw"]:
        checked(pin)
    raw=read(RUN/"native.json")
    sessions=raw["sessions"]
    assert [s["phase"] for s in sessions]==["send","cross-client-retry","recipient-resume","new-recipient-generation","new-generation-resume"]
    assert [s["client"] for s in sessions]==["typescript","python","typescript","typescript","python"]
    for s in sessions:
        r=s["response"]
        assert set(r["tools"])=={"capabilities","invoke"}
        name=r["server"]["name"] if s["client"]=="typescript" else r["server"]
        assert name=="EAIEF local reference" and result["started_at"]<=s["started"]<=s["finished"]<=result["ended_at"]
    send,retry,recipient,reissued,resume=[s["response"]["calls"] for s in sessions]
    state=raw["expected_state"]
    assert state["revision"]==5 and send[1]["body"]["projection"]=={"checkpoint_revision":5}
    assert send[2]["body"]["projection"]=={"task_state":state["task"],"step_state":state["step"]}
    assert send[3]["body"]["projection"]==recipient[1]["body"]["projection"]=={"operation_state":"verified"}
    assert recipient[0]["body"]["projection"]==resume[0]["body"]["projection"]=={"checkpoint_revision":5}
    assert send[0]["body"]["principal"]=={"tenant":"site_east","role":"requester","actor":"agent-one"}
    assert set(send[0]["body"]["operations"].values())=={"unmeasured"}
    assert set(send[-1]["body"]["operations"].values())=={"available"} and len(send[-1]["body"]["operations"])==4
    original,repeat,renewal=send[4],retry[0],reissued[0]
    assert [x["code"] for x in (original,repeat,renewal)]==[200,409,200]
    assert [x["body"]["status"] for x in (original,repeat,renewal)]==["sent","duplicate_refused","sent"]
    old_id,new_id=[x["body"]["delivery_id"] for x in (original,renewal)]
    assert old_id!=new_id and old_id==repeat["body"]["delivery_id"]
    with closing(sqlite3.connect((RUN/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        rows=db.execute("SELECT id,bytes,peer FROM receive ORDER BY id").fetchall()
    assert len(rows)==2 and {r[0] for r in rows}=={old_id,new_id}
    for key,payload,peer in rows:
        assert json.loads(payload)=={"approved_value":5,"delivery_id":key}
        assert re.fullmatch("[a-f0-9]{64}",peer)
    assert rows[0][2]==rows[1][2]
    assert raw["principals"]==[["site_east","agent-one","requester",1],["site_east","agent-two","analyst",2]]
    calls=[r for s in sessions for r in s["response"]["calls"]]
    assert [r["status"] for r in raw["trace"]]==[r["code"] for r in calls]
    audits=[tuple(r[:4]) for r in raw["audit"]]
    assert audits==[(1,"project_context","mcp","observed"),(1,"resume_task","mcp","observed"),
                    (1,"read_operation","mcp","observed"),(1,"handoff_task","mcp","sent"),
                    (1,"handoff_task","mcp","duplicate_refused"),(1,"resume_task","mcp","observed"),
                    (1,"read_operation","mcp","observed"),(1,"handoff_task","mcp","sent"),(2,"resume_task","mcp","observed")]
    proof=immutable(RUN/"independent-review.json",dict(program=ref(SELF),candidate=plan["candidate"],registration=reg,execution=end,
        sdk_versions={"typescript":plan["sdk"]["version"],"python":"1.30.0"},sessions=len(sessions),mcp_calls=len(calls),
        admitted_operations=len(send[-1]["body"]["operations"]),qualified_transport="local MCP stdio C1",
        operation_audits=len(audits),receipts=[key for key,_,_ in rows],cross_client_duplicate_writes=0,
        renewed_recipient_delivery_count=1,operational_generations=[1,2],usage=send[-1]["body"]["usage"]))
    return finish("mcp-interop-037",SELF,reg,end,[("W11-T03","PARTIAL",
        "Two official client SDKs reached the exact packaged product, measured four C1 operations, deduplicated a checkpoint handoff across independent client implementations and delivered again only after registered recipient generation changed. Named hosted profiles retain their own qualification requirements.",proof)],
        plan["dataset"],[proof,*result["raw"]],result["started_at"],result["ended_at"],[end],
        "Loopback native PostgreSQL and mTLS recipient; official TypeScript 1.26.0 and Python 1.30.0 clients using the staged isolated product's MCP server.")


if __name__=="__main__":
    print(verify())
