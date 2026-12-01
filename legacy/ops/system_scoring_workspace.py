"""Exercise CLI, HTTP, and the released U09 browser workflow, including declared nonzero score signals."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from time import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_scoring_ac18 import encode,pin,read,save,ref,now,ROOT,SELF as SCORER
from system_trace_release import paths,SERVICE

SELF=Path(__file__).resolve()


def worker(home,out,fixture):
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference import ReferenceHost,credential_hash
    from adapters.agent.reference.http import serve
    from eaief.ui import Workspace
    from eaief.ui.__main__ import http
    from eaief.ui.view_9 import EvaluationOps
    from eaief.observability import RunLedger
    docs=read(fixture/"frozen-inputs.json");index=read(fixture/"source-index.json");root=pin(encode(index));tenant=index["tenant"]
    with TemporaryDirectory(prefix="score-v9-") as tmp:
        work=Path(tmp);blobs=work/"blobs";blobs.mkdir()
        for v in [*docs["manifests"].values(),*docs["event_inputs"],*[d for rows in docs["groups"].values() for k,d in rows]]:
            raw=encode(v);(blobs/pin(raw)).write_bytes(raw)
        (work/"index.json").write_bytes(encode(index))
        origin=work/"sessions.sqlite";authority=work/"grants.sqlite";secret=secrets.token_urlsafe(32);ticket=secrets.token_urlsafe(32)
        with closing(sqlite3.connect(origin)) as db,db:
            db.executescript((home/"adapters/agent/reference/authority.sql").read_text("utf8"))
            db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(ticket),tenant,"auditor","auditor",int(time())+600,encode({"views":["U09"]})))
        with closing(sqlite3.connect(authority)) as db,db:
            db.execute("CREATE TABLE grants(token_hash,tenant,environment,scope,operation,expires REAL,enabled INTEGER)")
            db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?,1)",(pin(secret.encode()),tenant,"SIM",root,"report",time()+600))
        ledger={}
        for name,file in [("complete","repeat-1"),*[(r,r) for r in docs["groups"] if r.startswith("positive-count-")]]:
            target=work/(file+".sqlite");shutil.copyfile(fixture/(file+".sqlite"),target)
            ledger[name]=RunLedger(target,work,root,tenant,home/".runtime/verified/F11/tests/benchmark_record.schema.json",access=(authority,secret,"SIM"))
        def resolve(p):
            if (p["tenant"],p["actor"],p["role"])!=(tenant,"auditor","auditor"):raise PermissionError("auditor required")
            return dict(runs=ledger,profiles={})
        host=ReferenceHost(origin,None,None,None,None,None,None)
        base="/api/views/U09"
        with serve(host,workspace=Workspace({"U09":EvaluationOps(resolve)})) as context:
            port=context["port"]
            st,raw,_=http(port,ticket,base);assert st==200
            listing=json.loads(raw)
            shell=subprocess.run([sys.executable,"-I","-B",home/"src/eaief/ui/__main__.py","query","--port",str(port),"--view","U09"],
                                env=dict(os.environ,EAIEF_WORKSPACE_SESSION=ticket),capture_output=True,check=True)
            cli=json.loads(shell.stdout);assert cli["status"]==200 and cli["body"]["items"]==listing["items"]
            observations={}
            for row in listing["items"]:
                label=row["id"].removeprefix("run/");flag=label.removeprefix("positive-count-") if label!="complete" else None
                assert row["state"]==("partial" if flag else "verified") and row["summary"]["score"]==(None if flag else 1)
                raw_by_operation={}
                for op in ("tests","differences"):
                    st,raw,_=http(port,ticket,base,dict(operation=op,record_id=row["id"],revision=row["revision"],parameters={}))
                    assert st==200;raw_by_operation[op]=json.loads(raw)["result"]["summary"]
                counts=raw_by_operation["differences"]["observed_prohibited"]
                assert sum(counts.values())==int(bool(flag)) and (not flag or counts[flag]==1)
                assert raw_by_operation["tests"]["score"]==row["summary"]["score"]
                observations[label]=dict(row=row,operations=raw_by_operation)
            assert len(observations)==7
            save(out/"flags.json",dict(source=ref(fixture/"execution.json"),source_index=root,cli_rows=cli["body"]["items"],http=observations))


def run(ver,tag):
    release,pkg=paths(ver);out=release/"score-workspace"/tag;out.mkdir(parents=True)
    suite=["tests/ui/review_ops.py","tests/ui/review_ops_browser.py"]
    with ZipFile(pkg) as z:
        prefix="evidence/admission/project-development/dispatch/"
        p=json.loads(z.read(prefix+"current.json"))
        suite.append(prefix+p["dispatch"]["path"])
        assert ref(ROOT/suite[-1])["sha256"]==p["dispatch"]["sha256"]
    source=release/"ac18/run-001"
    save(out/"protocol.json",dict(registered_at=now(),candidate=ref(pkg),driver=ref(SELF),qualification=ref(source/"execution.json"),
        helpers=[ref(ROOT/n) for n in suite],expected="Six single positive metadata counts each produce partial state and null score, with the exact count still visible in differences; unflagged complete result 1.0. CLI and HTTP list match. Run front-end U09 full legacy suite in an isolated browser."))
    opening=now();temp=Path(gettempdir());codes={}
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="work-u09-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for f in suite:
            dest=home/f;dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.is_file():shutil.copyfile(ROOT/f,dest)
            assert dest.read_bytes()==(ROOT/f).read_bytes()
        for label,args in (("flags",[SELF,"worker",home,out,source]),
                ("browser",[home/suite[0],"U09",home/".runtime/verified",temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",temp/"e3q11a/dbt/python.exe",temp/"e3q11c/dbt/python.exe",sys.executable,temp/"eaief_e2_reportviewer_packages",temp/"eaief-e3-rdl-schema-1125",out/"browser"])):
            run=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args],cwd=ROOT,capture_output=True,timeout=650)
            (out/(label+".log")).write_bytes(run.stdout+run.stderr);codes[label]=run.returncode
    save(out/"execution.json",dict(started_at=opening,ended_at=now(),registration=ref(out/"protocol.json"),candidate=ref(pkg),exit_codes=codes,
        raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    assert not any(codes.values()),codes


if __name__=="__main__":
    if sys.argv[1]=="worker":worker(*map(Path,sys.argv[2:]))
    else:run(*sys.argv[1:])

