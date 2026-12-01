"""Exercise the installed reference SDK, MCP, host event hook and local sidecar."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir


def sidecar(home):
    sys.path.insert(0,str(home))
    from adapters.agent.reference.sdk import HostClient
    session=json.loads(sys.stdin.readline())
    client=HostClient(session["port"],session["token"])
    observation=client.request("project_context",dict(generation=session["generation"],fields=["checkpoint_revision"]))
    print(json.dumps(dict(pid=os.getpid(),observation=observation,capabilities=client.request())))


def worker(home,out):
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    from adapters.agent.reference.sdk import HostClient
    inputs=home/".runtime/verified"
    temp=Path(gettempdir()).resolve()
    with TemporaryDirectory(dir=home) as scratch,demo(inputs,temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(scratch)) as env,serve(env["host"]) as http:
        token=env["tokens"]["agent-two"]
        port=http["port"]
        client=HostClient(port,token)
        shot=dict(generation=1,fields=["checkpoint_revision"])
        observed=[]
        def on_commit(sql):
            if sql=="COMMIT":
                observed.append(client.request("project_context",shot))
        with closing(sqlite3.connect(home/"host-events.sqlite")) as local:
            local.execute("CREATE TABLE tasks(event TEXT)")
            local.set_trace_callback(on_commit)
            with local:
                local.execute("INSERT INTO tasks VALUES ('reviewed')")
            local.set_trace_callback(None)
            with local:
                local.execute("INSERT INTO tasks VALUES ('completed')")
            rows=local.execute("SELECT event FROM tasks ORDER BY rowid").fetchall()
        def query_sidecar():
            response=subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,"sidecar",home],
                                    input=json.dumps(dict(port=port,token=token,generation=1)).encode(),capture_output=True,check=True)
            return json.loads(response.stdout)
        fresh=query_sidecar()
        direct=client.request("project_context",shot)
        assert len(observed)==1 and fresh["pid"]!=os.getpid()
        assert fresh["observation"]==observed[0]==direct and direct["body"]["projection"]=={"checkpoint_revision":5}
        assert fresh["capabilities"]["body"]["mode"]=="C1"
        with closing(sqlite3.connect(env["origin"])) as watcher:
            audit=watcher.execute("SELECT generation,transport,operation,outcome,at FROM host_audit ORDER BY sequence").fetchall()
        data=dict(hook=observed,host_commits=rows,sidecar=fresh,parent_pid=os.getpid(),direct=direct,source_audit=audit)
        (out/"host-paths.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf8")


def run():
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import system_dispatch as d
    from reference_dispatch import atomic, content, decode, encoded, read, ref, require
    sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    key="W12-A14"
    ledger_ref=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger=read(ledger_ref)
    require(not ledger["nodes"][key]["waiting_on"] and ledger["nodes"]["S-SCOPE-"+key]["state"]=="AUTO_ADMITTED","Scope missing")
    base=d.RUN/"acceptance/host-paths"
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    c=datetime.now(timezone.utc)
    cards=ref(d.BASE/"tasks/session_cards.json")
    assets=[ref(d.ROOT/"tests/agent"/f) for f in ("reference_host.py","mcp_driver.py")]
    plan=dict(candidate=ledger["reference_candidate"],revision=d.REVISION,ledger=ledger_ref,cards=cards,node=key,
              scope=ledger["nodes"]["S-SCOPE-"+key]["receipt"],runner=ref(Path(__file__).resolve()),assets=assets,
              registered_at=c.isoformat(),until=(c+timedelta(minutes=20)).isoformat(),isolation="Synthetic local SDK/MCP, SQLite commit listener, separate SDK process",
              required=next(t["system_cases"] for t in read(cards)["tasks"] if t["id"]==key))
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        temp=Path(gettempdir()).resolve()
        exe=temp/"e3q11a/service/python.exe"
        with TemporaryDirectory(prefix="e3host-") as folder:
            home=Path(folder).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            for asset in assets:
                dest=home/asset["path"]
                if not dest.exists(): dest.write_bytes(content(asset))
                require(dest.read_bytes()==content(asset),"Fixture shadows installed file")
            commands=((home/assets[0]["path"],[home/".runtime/verified",temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",temp/"e3q11a/dbt/python.exe",out/"native"]),
                      (Path(__file__).resolve(),["worker",home,out]))
            for i,(script,args) in enumerate(commands):
                sub=subprocess.run([exe,"-I","-B","-X","utf8",script,*args],cwd=home,capture_output=True,timeout=400,
                                   env=dict(os.environ,TEMP=str(temp),TMP=str(temp)))
                atomic(out/f"step-{i}.log",sub.stdout+sub.stderr)
                require(sub.returncode==0,"Host check failed: "+str(out/f"step-{i}.log"))
        end.update(outcome="OBSERVED",raw=[ref(p) for p in [out/"host-paths.json",*sorted((out/"native").glob("*.json"))]])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    if len(sys.argv)==1: run()
    elif sys.argv[1]=="worker": worker(Path(sys.argv[2]),Path(sys.argv[3]))
    elif sys.argv[1]=="sidecar": sidecar(Path(sys.argv[2]))
