"""Exercise cross-client checkpoint transfer and same-release idempotency in the staged product."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
ROOT=SELF.parents[1]
BASE=ROOT/"evidence/system-revision/005"
RUN=BASE/"remediation-037/node-work/mcp-interop"
TEMP=(Path(os.environ["LOCALAPPDATA"])/"Temp").resolve()
SDK=Path(os.environ["APPDATA"])/"npm/node_modules/n8n/node_modules/@modelcontextprotocol/sdk"
TYPESCRIPT=SELF.with_name("report_mcp_typescript_037.mjs")
SERVICE=TEMP/"e3q11a/service/python.exe"
MCP=TEMP/"e3q11a/dbt/python.exe"
FIXTURE=ROOT/"evidence/reference-revision/20261130/admission/w11-host-004/fixture.json"
read=lambda p:json.loads(p.read_bytes())
now=lambda:datetime.now(timezone.utc).isoformat()


def execute(home):
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    rules=read(RUN/"registration.json")
    pg=TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(prefix="eaief-mcp-interop-",ignore_cleanup_errors=True) as scratch, \
         demo(home/".runtime/verified",pg,Path(scratch)) as host,serve(host["host"]) as http:
        def session(label,kind,actor,calls):
            server=str(home/"adapters/agent/reference/mcp_server.py")
            request=dict(credential=host["tokens"][actor],bridge=http["bridge"],port=http["port"],server=server,
                         calls=calls,python=str(MCP),sdk=str(SDK))
            cli=[shutil.which("node"),TYPESCRIPT] if kind=="typescript" else [MCP,"-I","-B",home/"tests/agent/mcp_driver.py"]
            started=now()
            response=subprocess.run(cli,input=json.dumps(request).encode(),capture_output=True,timeout=65,check=True)
            return dict(phase=label,client=kind,principal=actor,started=started,finished=now(),response=json.loads(response.stdout))
        cap={"name":"capabilities","arguments":{}}
        def op(name,fields,**kw):
            return dict(name="invoke",arguments=dict(operation=name,arguments=dict(generation=kw.pop("generation",1),fields=fields,**kw)))
        check=["checkpoint_revision"]
        handoff=op("handoff_task",check,recipient="agent-two",key=rules["business_key"])
        rounds=[session("send","typescript","agent-one",[
            cap,op("project_context",check),op("resume_task",["task_state","step_state"]),
            op("read_operation",["operation_state"]),handoff,cap]),
            session("cross-client-retry","python","agent-one",[handoff]),
            session("recipient-resume","typescript","agent-two",[op("resume_task",check),op("read_operation",["operation_state"])])]
        host["enroll"]("agent-two",host["tokens"]["agent-two"],2,host["profiles"]["agent-two"])
        rounds.append(session("new-recipient-generation","typescript","agent-one",[handoff]))
        rounds.append(session("new-generation-resume","python","agent-two",[op("resume_task",check,generation=2)]))
        with closing(sqlite3.connect(host["origin"])) as db:
            audit=db.execute("""SELECT generation,operation,transport,outcome,at FROM host_audit ORDER BY sequence""").fetchall()
            profiles=db.execute("SELECT tenant,actor,role,generation FROM host_sessions ORDER BY actor").fetchall()
        with closing(sqlite3.connect(host["sink"]["sink"])) as source,closing(sqlite3.connect(RUN/"recipient.sqlite")) as dest:
            source.backup(dest)
        raw=dict(sessions=rounds,audit=audit,principals=profiles,trace=http["trace"],expected_state=host["state"])
        with (RUN/"native.json").open("x",encoding="utf8") as f:
            json.dump(raw,f,indent=2,sort_keys=True)


def main():
    sys.path[:0]=[str(SELF.parent),str(ROOT/"tests/reference_revision/f4")]
    from verify_system_reuse import checked,ref
    from verify_system_root_causes_025 import immutable
    import candidate_env
    RUN.mkdir(parents=True,exist_ok=True)
    ledger=read(BASE/"dispatch/current.json")["ledger"]
    planfile=RUN/"registration.json"
    if planfile.exists():
        ledger=read(planfile)["ledger"]
    state=read(checked(ledger))
    assert state["nodes"]["S-SCOPE-W11-T03"]["state"]=="AUTO_ADMITTED"
    pkg=read(SDK/"package.json")
    assert (pkg["name"],pkg["version"],pkg["license"])==("@modelcontextprotocol/sdk","1.26.0","MIT")
    libfiles=["package.json","dist/esm/client/index.js","dist/esm/client/stdio.js","dist/esm/shared/protocol.js"]
    plan=immutable(planfile,dict(registered_at=read(planfile)["registered_at"] if planfile.exists() else now(),driver=ref(SELF),typescript=ref(TYPESCRIPT),
        candidate=state["reference_candidate"],ledger=ledger,dataset=ref(FIXTURE),business_key="ordinary-037-report-handoff",
        sdk=dict(name=pkg["name"],version=pkg["version"],license=pkg["license"],
                 files={name:sha256((SDK/name).read_bytes()).hexdigest() for name in libfiles}),
        rule="Both official SDKs must negotiate the staged product server, project/resume/read and transfer a checkpoint. Sending one business key via TypeScript and retrying via Python yields exactly one receiver row. After normal recipient re-enrollment there is one distinct second transfer. Confirm with mTLS SQLite receiver and independent SQL audit."))
    end=RUN/"end.json"
    if end.exists():
        r=read(end)
        assert r["registration"]==plan
        for item in r["raw"]:
            checked(item)
        return ref(end)
    start=now()
    with TemporaryDirectory(prefix="eaief-mcp-037-package-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve()
        candidate_env.CANDIDATE=checked(state["reference_candidate"])
        candidate_env.stage(home,"trial")
        proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"child",home],cwd=home,
            env=dict(os.environ,TEMP=str(TEMP),TMP=str(TEMP)),capture_output=True,timeout=380)
        (RUN/"worker.log").write_bytes(proc.stdout+proc.stderr)
        proc.check_returncode()
    return immutable(end,dict(registration=plan,started_at=start,ended_at=now(),
                              raw=[ref(RUN/name) for name in ("native.json","recipient.sqlite","worker.log")]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        execute(Path(sys.argv[2]))
    else:
        print(main())
