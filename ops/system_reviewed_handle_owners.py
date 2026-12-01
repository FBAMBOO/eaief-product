"""Verify native handle close on the creating thread and immediate teardown/restart of each private workspace."""
from contextlib import contextmanager,closing
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from threading import get_ident
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_owned_workspace_retirement import retire
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def worker(home,out):
    site=home/"integrations/20261130/context-inspector";ui=runpy.run_path(str(site/"workspace.py"));historic=runpy.run_path(str(site/"archived_resource.py"))
    ui["check_base"](reviewed=True);fixture=sys.modules["source_fixture"];factory=fixture.sqlite3.connect
    assert factory is sys.modules["workflow_fixture"].source_connection
    actual=[];notes=[]
    def probe(c):
        try:return ("readable",c.execute("SELECT 1").fetchone()[0])
        except sqlite3.ProgrammingError as e:
            msg=str(e).lower()
            if "closed" in msg:return ("closed",str(e))
            if "same thread" in msg:return ("thread-scoped",str(e))
            raise
    @contextmanager
    def record(path):
        mark={"sequence":len(actual),"file":Path(path).name,"owner":get_ident(),"opened_at":now()}
        with factory(path) as conn:
            actual.append(conn);notes.append(mark);mark["when_open"]=probe(conn);assert mark["when_open"][0]=="readable"
            try:yield conn
            finally:mark["leaving_transaction_at"]=now()
        mark["owner_after_return"]=get_ident();mark["native_after_return"]=probe(conn);mark["closed_at"]=now()
        assert mark["owner"]==mark["owner_after_return"] and mark["native_after_return"][0]=="closed"
    fixture.sqlite3=SimpleNamespace(connect=record);states=[]
    with TemporaryDirectory(prefix="retirement-host-") as tmp:
        base=Path(tmp).resolve();work=base/"same"
        for step in ("reviewed-first","reviewed-restart","archived-eight"):
            assert not work.exists();work.mkdir();n=len(actual);start=now()
            if step=="archived-eight":
                with historic["running"](work/"workspace.session") as views:seen=sorted(views)
            else:
                with ui["running"](work,ui["defaults"](),reviewed=True) as (_,_,space,_):seen=sorted(space.views)
            assert len(seen)==(8 if step=="archived-eight" else 9)
            owned=notes[n:];assert owned and all(m.get("native_after_return",[None])[0]=="closed" for m in owned)
            cross=[dict(sequence=n+i,result=probe(c)) for i,c in enumerate(actual[n:])]
            assert all(m["result"][0] in ("closed","thread-scoped") for m in cross)
            assert work.resolve().parent==base;retire(work);assert not work.exists()
            r=dict(mode=step,views=seen,opened_at=start,ended_at=now(),created=len(owned),owner_observations=owned,
                coordinator_observations=cross,immediate_removal=True)
            save(out/(step+".json"),r);states.append(r)
        # The same connection factory must still commit and roll back the ordinary SQLite context.
        tx=base/"ordinary.sqlite"
        with factory(tx) as okay:okay.execute("CREATE TABLE sample(i)");okay.execute("INSERT INTO sample VALUES(1)")
        try:
            with factory(tx) as failed:failed.execute("INSERT INTO sample VALUES(2)");raise ArithmeticError()
        except ArithmeticError:pass
        assert probe(okay)[0]==probe(failed)[0]=="closed"
        with closing(sqlite3.connect(tx)) as reader:assert reader.execute("SELECT i FROM sample").fetchall()==[(1,)]
        tx.unlink()
    save(out/"native.json",dict(actual_connections_observed=len(actual),owner_verified_closed=sum(m["native_after_return"][0]=="closed" for m in notes),
        views=[v["views"] for v in states],immediate_removals=len(states),native_commit_rollback_and_close=True))
def run(ver):
    release,pkg=paths(ver);out=release/"owned-handles/run-004";out.mkdir(parents=True)
    save(out/"protocol.json",dict(registered_at=now(),candidate=ref(pkg),runner=ref(SELF),prior=ref(release/"owned-handles/run-002/execution.json"),scope="Separate true closed-handle responses from SQLite's thread-affinity checks. Retain strong references; every owner must observe a successful read during its own connection context and an explicit closed-database response immediately after. The coordinator records distinct closed vs cross-thread responses and removes the folder immediately using Windows read-only git pack handling. Repeat both public historical entries."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="owned-observe-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial");tt=str(Path(gettempdir()).resolve())
        call=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],env={**os.environ,"TMP":tt,"TEMP":tt},cwd=ROOT,capture_output=True,timeout=1200)
        (out/"product.log").write_bytes(call.stdout+call.stderr)
    save(out/"execution.json",dict(candidate=ref(pkg),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit=call.returncode,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not call.returncode
if __name__=="__main__":
    if sys.argv[1]=="worker":worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(sys.argv[1])

