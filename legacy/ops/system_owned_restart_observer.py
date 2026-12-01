"""Observe the reviewed provider's scoped connections at the Python receiver boundary and reopen twice."""
from contextlib import closing,contextmanager
import sqlite3
from pathlib import Path
import os
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import SERVICE,paths
SELF=Path(__file__).resolve()
def worker(home,out):
    parts=home/"integrations/20261130/context-inspector";regular=runpy.run_path(str(parts/"workspace.py"));eight=runpy.run_path(str(parts/"archived_resource.py"))
    regular["check_base"](reviewed=True)
    fixture=sys.modules["source_fixture"];provider=fixture.sqlite3.connect
    assert provider is sys.modules["workflow_fixture"].source_connection
    opened=[];on_exit=[];rows=[]
    def is_closed(c):
        try:c.execute("SELECT 1")
        except sqlite3.ProgrammingError as err:return "closed" in str(err).lower()
        return False
    @contextmanager
    def observed(path):
        with provider(path) as conn:
            opened.append((Path(path).name,conn))
            yield conn
        on_exit.append((Path(path).name,is_closed(conn)))
    # This observer only delegates, records and holds the returned object. The original
    # provider is responsible for transaction completion and for closing the handle.
    fixture.sqlite3=SimpleNamespace(connect=observed)
    errors=[]
    with TemporaryDirectory(prefix="retirement-host-",ignore_cleanup_errors=True) as tmp:
        base=Path(tmp).resolve();work=base/"same";probe=base/"transaction.sqlite"
        with observed(probe) as good:good.execute("CREATE TABLE t(i)");good.execute("INSERT INTO t VALUES(1)")
        try:
            with observed(probe) as other:other.execute("INSERT INTO t VALUES(2)");raise ArithmeticError()
        except ArithmeticError:pass
        with closing(sqlite3.connect(probe)) as witness:assert witness.execute("SELECT i from t").fetchall()==[(1,)]
        assert is_closed(good) and is_closed(other);probe.unlink()
        for mode in ("reviewed-first","reviewed-restart","archived-eight"):
            assert not work.exists();work.mkdir()
            step=dict(mode=mode,start=now(),directory=work.name);index=len(opened)
            try:
                if mode=="archived-eight":
                    with eight["running"](work/"workspace.session") as items:step["views"]=sorted(items)
                else:
                    with regular["running"](work,regular["defaults"](),reviewed=True) as (_,_,view,_):step["views"]=sorted(view.views)
                step["observed_connections"]=[dict(file=n,closed=is_closed(v)) for n,v in opened[index:]]
                step["closed_after_provider_return"]=[s for s in on_exit if s[0]!="transaction.sqlite"]
                assert len(step["views"])==(8 if mode=="archived-eight" else 9)
                assert work.resolve().parent==base;shutil.rmtree(work);step["immediate_removal"]=not work.exists()
            except Exception as e:
                import traceback
                step["error"]=str(e);step["traceback"]=traceback.format_exc();errors.append(step["error"])
            finally:
                step["end"]=now();save(out/(mode+".json"),step);rows.append(step)
            if errors:break
    count=sum(len(row["observed_connections"]) for row in rows if "observed_connections" in row)
    result=dict(cycles=rows,actual_handle_count=count,fixture=Path(fixture.__file__).resolve().relative_to(home).as_posix(),
        retained_reference_count=len(opened),all_observed_closed=all(is_closed(c) for _,c in opened),direct_commit_and_rollback_handles_closed=True,errors=errors)
    save(out/"native.json",result)
    assert len(rows)==3 and not errors and all(r["immediate_removal"] for r in rows) and result["all_observed_closed"]
    assert count>=2
def run(ver,tag):
    release,pkg=paths(ver);out=release/"owned-handles"/tag;out.mkdir(parents=True)
    save(out/"protocol.json",dict(candidate=ref(pkg),driver=ref(SELF),registered_at=now(),prior=ref(release/"owned-handles/run-001/execution.json"),
        expected="Delegate to the sealed reviewed source provider, retain live Python handles and confirm they are closed after context exit. Observe the actual created handles, report all counts, two same-path reviewed restarts, eight-view archive, immediate removal, preservation of commit and rollback."))
    stamp=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="keep-closed-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial");tt=str(Path(gettempdir()).resolve())
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],cwd=ROOT,env={**os.environ,"TMP":tt,"TEMP":tt},capture_output=True,timeout=1200)
        (out/"run.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(candidate=ref(pkg),registration=ref(out/"protocol.json"),started_at=stamp,ended_at=now(),exit=p.returncode,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not p.returncode
if __name__=="__main__":
    if sys.argv[1]=="worker":worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(*sys.argv[1:])

