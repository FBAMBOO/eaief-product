"""Use real HTTP, official MCP stdio, PG checkpoint/operation reads and independent mTLS receipt readback."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from adapters.agent.reference.sdk import HostClient
from adapters.agent.reference.session_store import encode,decode


def save(path,v):path.write_text(json.dumps(v,indent=2,sort_keys=True,ensure_ascii=False)+"\n","utf8")


def run(inputs,pg,mcp_python,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,actual,want):
        checks.append(dict(test=name,observed=actual,expected=want,passed=actual==want))
        if actual!=want:
            save(out/"failure.json",checks[-1])
            raise AssertionError(checks[-1])
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp,demo(inputs,pg,Path(temp)) as d,serve(d["host"]) as http:
        tokens=d["tokens"]
        def call(token,op,args):
            return HostClient(http["port"],token).request(op,args)
        def body(generation,fields,**kwargs):return dict(generation=generation,fields=fields,**kwargs)
        shot=body(1,["checkpoint_revision"])
        def mcp(token,calls):
            data=dict(credential=token,bridge=http["bridge"],port=http["port"],server=str(ROOT/"adapters/agent/reference/mcp_server.py"),calls=calls)
            reply=subprocess.run([mcp_python,"-I","-B",ROOT/"tests/agent/mcp_driver.py"],
                      input=json.dumps(data).encode(),capture_output=True,check=True,timeout=45)
            parsed=json.loads(reply.stdout)
            check("official mcp negotiation "+str(len(checks)),bool(parsed["protocol"] and sorted(parsed["tools"])==["capabilities","invoke"]),True)
            return parsed["calls"]
        mk=lambda op,args:dict(name="invoke",arguments=dict(operation=op,arguments=args))
        cap=dict(name="capabilities",arguments={})
        a=tokens["agent-one"];b=tokens["agent-two"]
        check("current-user protected ephemeral credential",decode(encode({"test":"fixture"})),{"test":"fixture"})
        check("no prior probes",set(HostClient(http["port"],a).request()["body"]["operations"].values())=={"unmeasured"},True)
        check("fresh HTTP principal",call(a,"project_context",shot),dict(code=200,body=dict(status="observed",projection=dict(checkpoint_revision=5))))
        check("HTTP resume includes actual step and checkpoint",call(a,"resume_task",body(1,["task_state","step_state"]))["body"]["projection"],
              dict(task_state=d["state"]["task"],step_state=d["state"]["step"]))
        check("W09 actual operation",call(a,"read_operation",body(1,["operation_state"]))["body"]["projection"],dict(operation_state="verified"))
        check("HTTP narrow current recipient",call(b,"project_context",shot)["code"],200)
        check("cannot negotiate extra reader fields",call(b,"project_context",body(1,["plan_kind"]))["code"],403)
        check("unknown confidential field",call(a,"project_context",body(1,["source_private"]))["code"],400)
        check("wrong recipient",call(a,"handoff_task",dict(shot,recipient="other",key="h"))["code"],403)
        check("generation must be typed",call(a,"project_context",body(True,["checkpoint_revision"]))["code"],400)
        check("caller cannot provide principal",call(a,"project_context",dict(shot,principal="someone"))["code"],400)
        check("cannot reuse other direction",call(b,"handoff_task",dict(shot,recipient="agent-one",key="h"))["code"],403)
        http_ack=call(a,"handoff_task",dict(shot,recipient="agent-two",key="http-one"))
        check("W02 transfer acknowledged",http_ack["body"]["status"],"sent")
        check("HTTP duplicate no new disclosure",call(a,"handoff_task",dict(shot,recipient="agent-two",key="http-one"))["body"]["status"],"duplicate_refused")
        first=mcp(a,[cap,mk("project_context",shot),mk("resume_task",shot),mk("read_operation",body(1,["operation_state"])),
                     mk("handoff_task",dict(shot,recipient="agent-two",key="mcp-one")),cap])
        check("actual MCP profiled separately",set(first[0]["body"]["operations"].values())=={"unmeasured"},True)
        check("real MCP numerical projection",first[1]["body"]["projection"],{"checkpoint_revision":5})
        check("real MCP checkpoint",(first[2]["code"],first[2]["body"]["projection"]),(200,{"checkpoint_revision":5}))
        check("real MCP broker status",first[3]["body"]["projection"],{"operation_state":"verified"})
        check("real MCP sends one real handoff",first[4]["body"]["status"],"sent")
        check("only measured per-operation MCP claims",set(first[-1]["body"]["operations"].values())=={"available"},True)
        check("closed host has C1 and unobservable usage",list(first[-1]["body"][k] for k in ("mode","usage")),["C1","unobservable"])
        sink=d["sink"];sink["lost"][0]=True
        lost=call(a,"handoff_task",dict(shot,recipient="agent-two",key="unknown"))
        check("lost acknowledgement",lost["body"]["status"],"unknown_effect")
        check("unknown not resent",call(a,"handoff_task",dict(shot,recipient="agent-two",key="unknown"))["body"]["status"],"unknown_effect")
        sink["lost"][0]=False
        with closing(sqlite3.connect(sink["sink"])) as db:
            received=[dict(data=json.loads(row),peer=peer) for row,peer in db.execute("SELECT bytes,peer FROM receive ORDER BY id")]
        check("three observed real deliveries",len(received),3)
        check("receiver saw only narrow pinned numeric fields",all(set(r["data"])=={"approved_value","delivery_id"} and r["data"]["approved_value"]==5
              and len(r["peer"])==64 for r in received),True)
        check("receiver IDs match distinct boundaries",sorted(r["data"]["delivery_id"] for r in received),
              sorted(x["body"]["delivery_id"] for x in (http_ack,first[4],lost)))
        save(out/"independent-receiver.json",received)
        admin=d["execution"]["admin"]
        admin.execute("UPDATE pep_grant SET enabled=false WHERE boundary='egress'")
        check("no qualification after egress withdrawal",HostClient(http["port"],a).request()["body"]["operations"]["handoff_task"],"unmeasured")
        check("real source/egress denial",call(a,"handoff_task",dict(shot,recipient="agent-two",key="withdrawn"))["body"]["status"],"denied")
        admin.execute("UPDATE pep_grant SET enabled=true WHERE boundary='egress'")
        receiver_original=d["profiles"]["agent-two"]
        d["enroll"]("agent-two",b,2,dict(receiver_original,operations=["read_operation"]))
        check("withdrawn receiving operation invalidates advertised handoff",HostClient(http["port"],a).request()["body"]["operations"]["handoff_task"],"unmeasured")
        check("receiver with only other operations cannot receive",call(a,"handoff_task",dict(shot,recipient="agent-two",key="revoked-receiver"))["code"],403)
        d["enroll"]("agent-two",b,3,receiver_original)
        check("new receiver generation requires a fresh handoff probe",HostClient(http["port"],a).request()["body"]["operations"]["handoff_task"],"unmeasured")
        next_token=secrets.token_urlsafe(32)
        d["enroll"]("agent-one",next_token,2,dict(d["profiles"]["agent-one"],fields=["checkpoint_revision"]))
        second=mcp(a,[cap,mk("project_context",shot)])
        check("disconnected old MCP token cannot resume",[r["code"] for r in second],[403,403])
        third=mcp(next_token,[cap,mk("resume_task",shot),mk("resume_task",body(2,["plan_kind"])),mk("resume_task",body(2,["checkpoint_revision"])),cap])
        check("new MCP token cannot replay old generation",third[1]["code"],403)
        check("new recipient narrower than sender",third[2]["code"],403)
        check("new authenticated narrower checkpoint",third[3]["body"]["projection"],{"checkpoint_revision":5})
        check("generation refresh recomputes probes",third[4]["body"]["operations"]["resume_task"],"available")
        check("old HTTP credential withdrawn",call(a,"project_context",shot)["code"],403)
        d["renew"](2,permit=False)
        check("actual workflow authority invalidates old projection",call(next_token,"resume_task",body(2,["checkpoint_revision"]))["code"],403)
        save(out/"transport.json",http["trace"])
        with closing(sqlite3.connect(d["origin"])) as db:
            audit=db.execute("SELECT generation,transport,operation,outcome,at FROM host_audit ORDER BY sequence").fetchall()
        save(out/"audit.json",audit)
        check("stable phase trace across both tested routes",set(r[1] for r in audit)=={"http","mcp"},True)
        check("true source and egress role replicated",len(admin.execute("SELECT DISTINCT boundary FROM pep_audit").fetchall()),2)
    save(out/"checks.json",checks)
    node="W11-T01";dispatch=ROOT/"evidence/admission/project-development/dispatch"
    read=lambda p:json.loads(p.read_bytes())
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    curr=read(dispatch/"current.json");registry=read(dispatch/curr["registry"]["path"])["records"]
    if node not in read(dispatch/curr["dispatch"]["path"])["ready"] and registry.get(node,{}).get("status")!="ACCEPTED":
        raise ValueError("Ineligible")
    card=next(n for n in read(inputs/"plan/dispatch/dag.json")["nodes"] if n["id"]==node)
    files=list((ROOT/"adapters/agent/reference").glob("*.py"))+list((ROOT/"adapters/agent/reference").glob("*.sql"))
    files+=[ROOT/"tests/agent"/x for x in ("mcp_driver.py","workflow_fixture.py","receiver_fixture.py","reference_host.py")]
    result=dict(node_id=node,producer_id="Codex /root/platform",at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),
       components={p.relative_to(ROOT).as_posix():sha(p) for p in files},inputs={k:sha(inputs/k) for k in card["detail"]["inputs"]},
       upstream={k:registry[k]["subject_sha256"] for k in card["deps"]},evidence={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()},
       replay="service/python -I -B tests/agent/reference_host.py .runtime/verified <pg bin> <dbt python with pinned MCP 1.30.0> <fresh>",
       scope="Per-operation probes over actual HTTP and official MCP stdio; two current roles, PG checkpoint W03, M05 context, M07 plan, M11 operation and W02 native mTLS receiver. Local C1.",
       limits="Only these four reference operations; no hosted vendor account, externally controlled agent or provider usage qualification.")
    save(out/"manifest.json",result)
    print(node,len(checks),sha(out/"manifest.json"))


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
