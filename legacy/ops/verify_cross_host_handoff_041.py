"""Reconcile the two CLI senders and the distinct recipient with the 024 engine and durable inbox."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_codex_mcp_039
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-041/cross-host-handoff"


def sender(phase):
    client=read(BASE/phase/"client.json")
    wire=read(BASE/phase/"mcp-wire.json")
    assert client["uid"]==61342 and client["code"]==0 and client["version"]=="2.1.273 (Claude Code)"
    assert len(client["routes"].strip().splitlines())==1 and [r["step"] for r in client["protocol"]]==list(range(6))
    assert len(client["protocol"][-1]["received"])==5 and all(not r["error"] for r in client["protocol"][-1]["received"])
    [req]=[k for k in wire if k.endswith(".req")]
    calls=[r for r in wire[req] if r.get("method")=="tools/call"]
    assert len(calls)==5 and calls[0]["params"]=={"name":"capabilities","arguments":{}}
    assert any(r.get("method")=="initialize" and r["params"]["clientInfo"]["name"]=="claude-code" for r in wire[req])
    a=[r["params"]["arguments"] for r in calls[1:]]
    assert [r["operation"] for r in a]==["project_context","resume_task","read_operation","handoff_task"]
    assert a[-1]["arguments"]=={"fields":["checkpoint_revision"],"generation":1,"recipient":"agent-two","key":"claude-041"}
    responses={r["id"]:r["result"] for r in wire[req[:-4]+".res"] if "result" in r}
    return json.loads(client["stdout"])["session_id"],[json.loads(responses[r["id"]]["content"][0]["text"]) for r in calls]


def verify():
    end=ref(BASE/"end.json")
    run=read(checked(end))
    plan=read(checked(run["registration"]))
    assert run["code"]==0 and plan["verifier"]==ref(Path(__file__).resolve())
    for item in run["raw"]+plan["drivers"]+[plan["program"],plan["previous_sender"],plan["ledger"]]:
        checked(item)
    first,a=sender("send")
    second,b=sender("reconnect")
    assert first!=second
    verify_codex_mcp_039.RUN=BASE
    other,c=verify_codex_mcp_039.population("receive")
    assert c[0]["body"]["principal"]["actor"]=="agent-two" and a[0]["body"]["principal"]["actor"]==b[0]["body"]["principal"]["actor"]=="agent-one"
    origin=read(BASE/"origin.json")
    assert a[1:4]==b[1:4] and c[1]["body"]["projection"]==a[1]["body"]["projection"]=={"checkpoint_revision":5}
    assert c[2]["body"]["projection"]==a[3]["body"]["projection"]=={"operation_state":"verified"}
    assert [r["body"]["status"] for r in (a[-1],b[-1])]==["sent","duplicate_refused"]
    ticket=a[-1]["body"]["delivery_id"]
    assert b[-1]["body"]["delivery_id"]==ticket
    with closing(sqlite3.connect((BASE/"inbox.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        [(identity,payload,peer)]=db.execute("select id,bytes,peer from receive")
        assert identity==ticket and json.loads(payload)=={"delivery_id":ticket,"approved_value":5} and re.fullmatch("[0-9a-f]{64}",peer)
    assert [s["status"] for s in origin["trace"]]==[r["code"] for group in (a,b,c) for r in group]
    assert [r[3] for r in origin["audit"]]==["observed"]*3+["sent"]+["observed"]*3+["duplicate_refused"]+["observed"]*2
    return immutable(BASE/"independent-review.json",dict(program=ref(Path(__file__).resolve()),end=end,
        sender_sessions=[first,second],recipient_session=other,operations=[len(a),len(b),len(c)],
        outgoing_handoff_attempts=2,receiver_rows=1,delivery=ticket,origin_audits=len(origin["audit"]),
        scope="Same registered local C1 scope, fresh Claude Code clients, and actual Codex recipient. Both clients used offline fixtures. Remote account and policy observations require their corresponding hosts."))


if __name__=="__main__":
    print(verify())
