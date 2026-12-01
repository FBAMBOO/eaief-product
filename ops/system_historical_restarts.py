"""Hold references to actual historical SQLite connections across two consecutive workspace lifecycles."""
from contextlib import closing
from pathlib import Path
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
from tempfile import gettempdir,TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def worker(home,out):
    site=home/"integrations/20261130/context-inspector";ui=runpy.run_path(str(site/"workspace.py"));old=runpy.run_path(str(site/"archived_resource.py"))
    router=site/"reviewed_workflow.py";connections=[]
    def opened(event,args):
        if event!="sqlite3.connect/handle":return
        fr=sys._getframe(1)
        if fr.f_code.co_name=="source_connection" and Path(fr.f_code.co_filename).resolve()==router:connections.append(args[0])
    def closed(conn):
        try:conn.execute("select 1")
        except sqlite3.ProgrammingError as err:return "closed" in str(err).lower()
        return False
    sys.addaudithook(opened)
    cycles=[]
    with TemporaryDirectory(prefix="owned-sqlite-") as parent:
        private=Path(parent).resolve()
        path=private/"same-workspace"
        for label in ("reviewed-first","reviewed-restart","archived-eight"):
            assert not path.exists();path.mkdir();n=len(connections);begin=now()
            if label=="archived-eight":
                with old["running"](path/"workspace.session") as views:
                    ids=sorted(views);while_serving=[closed(c) for c in connections[n:]]
            else:
                with ui["running"](path,ui["defaults"](),reviewed=True) as (_,_,view,_):
                    ids=sorted(view.views);while_serving=[closed(c) for c in connections[n:]]
            assert len(ids)==(8 if label=="archived-eight" else 9) and len(while_serving)>=2 and all(while_serving)
            assert all(closed(c) for c in connections[n:]) and path.resolve().parent==private
            shutil.rmtree(path)
            result=dict(label=label,started_at=begin,closed_at=now(),views=ids,observed_owned_while_live=len(while_serving),
                closed_while_serving=while_serving,all_previous_handles_closed=all(closed(c) for c in connections),immediate_removal=not path.exists())
            save(out/(label+".json"),result);cycles.append(result)
        selected=runpy.run_path(str(router))["source_connection"];example=private/"transaction.sqlite"
        with selected(example) as conn:conn.execute("create table receipt(id integer)");conn.execute("insert into receipt values (1)")
        try:
            with selected(example) as rolled:
                rolled.execute("insert into receipt values (2)")
                raise ArithmeticError("controlled rollback")
        except ArithmeticError:pass
        with closing(sqlite3.connect(example)) as observer:rows=observer.execute("select id from receipt").fetchall()
        assert rows==[(1,)] and closed(conn) and closed(rolled);example.unlink();assert not example.exists()
        save(out/"transactions.json",dict(committed_rows=rows,commit_handle_closed=closed(conn),rollback_handle_closed=closed(rolled),immediate_removal=True))
    save(out/"native.json",dict(cycles=cycles,pool_kept_strong_references=len(connections),all_closed=all(closed(c) for c in connections)))
def run(ver):
    dest,pkg=paths(ver);out=dest/"owned-handles/run-001";out.mkdir(parents=True)
    save(out/"protocol.json",dict(registered_at=now(),driver=ref(SELF),candidate=ref(pkg),previous=ref(paths("023")[0]/"reviewed-shutdown/run-001/execution.json"),
        expected="Two nine-view historical runs sequentially reopen the same directory, followed by the archived eight-view run. Observe each actual SQLite connection created by the adapter, keep references alive, check closed during serving and on exit, and immediately remove the private directory. Commit and rollback retain their original SQLite behavior."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="restarts024-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial");tt=str(Path(gettempdir()).resolve())
        f=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],env={**os.environ,"TMP":tt,"TEMP":tt},cwd=ROOT,capture_output=True,timeout=1100);(out/"process.log").write_bytes(f.stdout+f.stderr)
    save(out/"execution.json",dict(revision="CR-F2-005",registration=ref(out/"protocol.json"),candidate=ref(pkg),started_at=start,ended_at=now(),exit=f.returncode,raw=[ref(p) for p in sorted(out.iterdir()) if p.is_file()]))
    assert not f.returncode
if __name__=="__main__":
    if sys.argv[1]=="worker":worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(sys.argv[1])

