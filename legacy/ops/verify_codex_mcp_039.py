"""Compare native Codex RPC, MCP wires, Core audit and independent recipient storage."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3

from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-039/codex-mcp/run/001"


def population(phase):
    client=read(RUN/phase/"client.json")
    assert client["phase"]==phase and client["uid"]==61342 and client["client"]=="codex-cli 0.172.0"
    assert len(client["routes"].strip().splitlines())==1  # Linux kernel routes table header; no route entries.
    methods=[r["request"]["method"] for r in client["transcript"]]
    assert set(methods)=={"initialize","thread/start","mcpServerStatus/list","mcpServer/tool/call"}
    assert methods[:2]==["initialize","thread/start"] and not any(name.startswith("turn/") for name in client["notifications"])
    session=client["transcript"][1]
    assert session["request"]["params"]["ephemeral"] and session["result"]["modelProvider"]=="no_model"
    ident=session["result"]["thread"]["id"]
    assert ident==client["thread"]
    calls=[]
    for r in client["transcript"][2:]:
        p=r["request"]["params"]
        assert p["threadId"]==ident
        if r["request"]["method"]=="mcpServerStatus/list":
            connected=[s for s in r["result"]["data"] if s["runtimeStatus"]=="connected"]
            if connected:
                assert len(connected)==1 and connected[0]["serverInfo"]["name"]=="EAIEF local reference"
                assert {"capabilities","invoke"}==set(connected[0]["tools"])
        else:
            assert p["server"]=="eaief"
            calls.append(r)
    wire=read(RUN/phase/"mcp-wire.json")
    [request_key]=[name for name in wire if name.endswith(".req")]
    requests=wire[request_key]
    responses={r["id"]:r["result"] for r in wire[request_key.replace(".req",".res")]}
    assert set(responses)=={r["id"] for r in requests if "id" in r}
    start=requests[0]
    assert start["method"]=="initialize" and start["params"]["clientInfo"]=={"name":"codex-mcp-client","title":"Codex","version":"0.172.0"}
    assert responses[start["id"]]["serverInfo"]=={"name":"EAIEF local reference","version":"1.30.0"}
    native=[r for r in requests if r["method"]=="tools/call"]
    assert len(calls)==len(native)
    evidence=[]
    for app,req in zip(calls,native):
        p=app["request"]["params"]
        assert req["params"]["name"]==p["tool"] and req["params"]["arguments"]==p["arguments"]
        assert app["result"]==responses[req["id"]] and app["result"]["isError"] is False
        [content]=app["result"]["content"]
        assert content["type"]=="text"
        evidence.append(json.loads(content["text"]))
    return ident,evidence


def verify():
    end=ref(RUN/"end.json")
    result=read(checked(end));reg=result["registration"];plan=read(checked(reg))
    assert plan["oracle"]==ref(SELF) and plan["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip")
    for pin in [plan[k] for k in ("driver","guest","jail","fixture","authority","supply","ledger")]+result["raw"]:
        checked(pin)
    component=read(checked(plan["supply"]))["components"]
    assert all(component[name]["sha256"]==digest for name,digest in plan["components"].items())
    phases=["send","reconnect","receive"]
    sessions,observed=zip(*(population(name) for name in phases))
    assert len(set(sessions))==3 and list(map(len,observed))==[7,2,3]
    send,retry,recipient=observed
    origin=read(RUN/"origin.json")
    state=origin["state"]
    assert state["revision"]==5
    assert send[1]["body"]["projection"]=={"checkpoint_revision":5}
    assert send[2]["body"]["projection"]=={"task_state":state["task"],"step_state":state["step"]}
    assert recipient[1]["body"]["projection"]=={"checkpoint_revision":5}
    for response in (send[3],recipient[2]):
        assert response["body"]["projection"]=={"operation_state":"verified"}
    for cap,actor in [(send[0],"agent-one"),(send[-1],"agent-one"),(retry[0],"agent-one"),(recipient[0],"agent-two")]:
        assert cap["body"]["principal"]["actor"]==actor and cap["body"]["principal"]["tenant"]=="site_east"
        assert cap["body"]["usage"]=="unobservable"
    assert set(send[0]["body"]["operations"].values())=={"unmeasured"}
    assert send[-1]["body"]["operations"]==retry[0]["body"]["operations"]==dict.fromkeys(plan["operations"],"available")
    hand=[send[4],send[5],retry[1]]
    [ticket]={r["body"]["delivery_id"] for r in hand}
    assert [r["body"]["status"] for r in hand]==["sent","duplicate_refused","duplicate_refused"]
    with closing(sqlite3.connect((RUN/"inbox.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
        [(identity,payload,peer)]=db.execute("SELECT id,bytes,peer FROM receive")
        assert ticket==identity and json.loads(payload)=={"approved_value":5,"delivery_id":ticket} and re.fullmatch("[0-9a-f]{64}",peer)
    assert [r["status"] for r in origin["trace"]]==[r["code"] for group in observed for r in group]
    expected=[("project_context","observed"),("resume_task","observed"),("read_operation","observed"),("handoff_task","sent"),
              ("handoff_task","duplicate_refused"),("handoff_task","duplicate_refused"),("resume_task","observed"),("read_operation","observed")]
    assert [(name,outcome) for _,name,_,outcome,_ in origin["audit"]]==expected
    assert all(g==1 and tr=="mcp" for g,_,tr,_,_ in origin["audit"])
    windows=origin["windows"]
    assert [(r["phase"],r["principal"]) for r in windows]==list(zip(phases,["agent-one","agent-one","agent-two"]))
    stamps=[result["started"],*[v for w in windows for v in (w["started"],w["ended"])],result["ended"]]
    assert stamps==sorted(stamps)
    for w,rows in zip(windows,(origin["audit"][:5],origin["audit"][5:6],origin["audit"][6:])):
        low,high=[int(datetime.fromisoformat(w[k]).timestamp()) for k in ("started","ended")]
        assert all(low<=r[-1]<=high for r in rows)
    proof=immutable(RUN/"independent-review.json",dict(program=ref(SELF),registration=reg,execution=end,
        product=plan["candidate"],native_client="Codex Linux app-server 0.172.0",product_mcp="1.30.0",control="C1",
        sessions=sessions,windows=windows,tool_calls=sum(map(len,observed)),qualification=plan["operations"],source_audits=len(expected),
        recipient_row=ticket,handoff_attempts=3,recipient_rows=1,model_turns=0,model_usage="unobservable",
        scope="The staged product's four normal MCP operations, guest host restart and recipient resume. A separate managed ChatGPT account and hosted generation remain distinct subjects."))
    return finish("codex-mcp-039",SELF,reg,end,[("W11-T03","PARTIAL",
        "The genuine offline Codex app-server discovered the staged product and exercised all four normal MCP C1 operations. Three new client processes, two principals, eight Core audits and one mTLS inbox row independently confirm retry and handoff.",proof)],
        plan["fixture"],[proof,*result["raw"]],result["started"],result["ended"],[end],
        "Three isolated Linux network and mount namespaces. Only an explicitly bound MCP stdio transport reached the isolated 024 Core and the synthetic recipient.")


if __name__=="__main__":
    print(verify())
