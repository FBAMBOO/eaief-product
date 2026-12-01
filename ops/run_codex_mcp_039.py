"""Enroll and run the isolated real Codex client against the MCP server in distribution 024."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Event, Thread
from time import sleep

SELF=Path(__file__).resolve()
ROOT=SELF.parents[1]
AREA=ROOT/"evidence/system-revision/005/remediation-039/codex-mcp"
TEMP=Path(gettempdir())
ASSETS=TEMP/"eaief-vendor-offline-007"
GUEST=SELF.with_name("codex_mcp_guest_039.py")
JAIL=GUEST.with_suffix(".sh")
MCP=TEMP/"e3q11a/dbt/python.exe"
SERVICE=TEMP/"e3q11a/service/python.exe"


def now():
    return datetime.now(timezone.utc).isoformat()


def mounted(p):
    return "/mnt/host/"+p.drive[0].lower()+p.as_posix()[2:]


def bridge(channel,command,environment,stop):
    with subprocess.Popen(command,env=environment,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,bufsize=0) as mcp:
        with channel.with_suffix(".res").open("xb",buffering=0) as output:
            def copy_back():
                for line in mcp.stdout:
                    output.write(line)
            back=Thread(target=copy_back,daemon=True)
            back.start()
            with channel.open("rb") as requests:
                while not stop.is_set():
                    line=requests.readline()
                    if line:
                        mcp.stdin.write(line)
                        mcp.stdin.flush()
                    else:
                        sleep(.02)
            mcp.terminate()
            mcp.wait(timeout=8)
            back.join(timeout=3)


def client_phase(phase,mail,home,http,credential,out):
    mail.mkdir()
    out.mkdir()
    environment=dict(os.environ,EAIEF_HOST_SESSION=credential,EAIEF_HOST_BRIDGE=http["bridge"])
    server=[str(MCP),"-I","-B",str(home/"adapters/agent/reference/mcp_server.py"),str(http["port"])]
    stop=Event()
    active={}
    def serve_channels():
        while not stop.is_set():
            for channel in mail.glob("*.req"):
                if channel not in active:
                    t=Thread(target=bridge,args=(channel,server,environment,stop))
                    active[channel]=t
                    t.start()
            sleep(.02)
    monitor=Thread(target=serve_channels)
    monitor.start()
    started=now()
    try:
        command=["wsl","-d","docker-desktop","--","unshare","-m","-n","-p","-i","-u","-f","--kill-child",
                 "sh", *map(mounted,[JAIL,ASSETS,GUEST,mail]),phase]
        r=subprocess.run(command,capture_output=True,timeout=105)
        (out/"guest.log").write_bytes(r.stderr)
        (out/"client.json").write_bytes(r.stdout)
        r.check_returncode()
    finally:
        stop.set()
        monitor.join()
        for t in active.values():
            t.join()
        # The product credential is bound inside the Windows Core process. The channel carries standard MCP only.
        traffic={p.name:[json.loads(l) for l in p.read_bytes().splitlines()] for p in sorted(mail.iterdir())}
        (out/"mcp-wire.json").write_text(json.dumps(traffic,sort_keys=True),encoding="utf8")
    return dict(phase=phase,started=started,ended=now())


def execute(home,out):
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    pg=TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(prefix="eaief-codex-mcp-channels-") as scratch:
        scratch=Path(scratch)
        with demo(home/".runtime/verified",pg,scratch/"service") as host, serve(host["host"]) as http:
            windows=[]
            for phase,principal in [("send","agent-one"),("reconnect","agent-one"),("receive","agent-two")]:
                window=client_phase(phase,scratch/phase,home,http,host["tokens"][principal],out/phase)
                windows.append(dict(window,principal=principal))
            with closing(sqlite3.connect(host["origin"])) as db:
                audits=db.execute("SELECT generation,operation,transport,outcome,at FROM host_audit ORDER BY sequence").fetchall()
            with closing(sqlite3.connect(host["sink"]["sink"])) as db,closing(sqlite3.connect(out/"inbox.sqlite")) as dest:
                db.backup(dest)
            (out/"origin.json").write_text(json.dumps(dict(audit=audits,trace=http["trace"],state=host["state"],windows=windows)),encoding="utf8")


def main(kind,attempt):
    sys.path[:0]=[str(SELF.parent),str(ROOT/"tests/reference_revision/f4")]
    import candidate_env
    from verify_system_reuse import checked,ref,read
    from verify_system_root_causes_025 import immutable
    assert kind in ("smoke","run") and len(attempt)==3 and attempt.isdigit()
    out=AREA/kind/attempt
    out.mkdir(exist_ok=True,parents=True)
    inputs=ROOT/"evidence/reference-revision/20261130/admission"
    supplied=ref(inputs/"vendor-chat-008/preflight.json")
    candidate=ref(ROOT/"evidence/system-revision/005/release-024/candidate/EAIEF-REF.zip")
    components={}
    for name in ("codex","runtime.tgz"):
        with (ASSETS/name).open("rb") as data:
            digest=file_digest(data,"sha256").hexdigest()
        assert read(checked(supplied))["components"][name]["sha256"]==digest
        components[name]=digest
    plan=out/"registration.json"
    ledger=read(plan)["ledger"] if plan.exists() else read(ROOT/"evidence/system-revision/005/dispatch/current.json")["ledger"]
    state=read(checked(ledger))
    assert state["reference_candidate"]==candidate and state["nodes"]["S-SCOPE-W11-T03"]["state"]=="AUTO_ADMITTED"
    registration=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else now(),driver=ref(SELF),
        guest=ref(GUEST),jail=ref(JAIL),components=components,supply=supplied,candidate=candidate,ledger=ledger,
        fixture=ref(inputs/"w11-host-004/fixture.json"),authority=ref(inputs/"w11-host-004/asset-authorization.json"),
        operations=["project_context","resume_task","read_operation","handoff_task"],principal="agent-one",
        oracle=ref(SELF.with_name("verify_codex_mcp_039.py")),
        recipient="agent-two",control="C1",subject="Linux Codex 0.172.0 app-server MCP, no model turns, local isolated Core"))
    end=out/"end.json"
    if end.exists():
        result=read(end)
        assert result["registration"]==registration
        for pin in result["raw"]: checked(pin)
        return ref(end)
    assert not (out/"worker.log").exists(), "Use a new fixed attempt after a failed run"
    started=now()
    with TemporaryDirectory(prefix="eaief-039-mcp-product-",ignore_cleanup_errors=True) as t:
        home=Path(t).resolve()
        candidate_env.CANDIDATE=checked(candidate)
        candidate_env.stage(home,"trial")
        r=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"child",home,out],capture_output=True,timeout=165)
        (out/"worker.log").write_bytes(r.stdout+r.stderr)
        r.check_returncode()
    files=["origin.json","inbox.sqlite","worker.log"]
    files.extend(phase+"/"+name for phase in ("send","reconnect","receive") for name in ("guest.log","client.json","mcp-wire.json"))
    return immutable(end,dict(registration=registration,started=started,ended=now(),raw=[ref(out/name) for name in files]))


if __name__=="__main__":
    if sys.argv[1]=="child":
        execute(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        print(main(*sys.argv[1:]))
