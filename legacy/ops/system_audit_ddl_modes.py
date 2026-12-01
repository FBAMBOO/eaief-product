"""Observe the native PostgreSQL schema actually created by each named workspace mode."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
SQL="src/eaief/audit/001_transactional_events.sql"
ALT="src/eaief/audit/reviewed_transactional_events.sql"
MODES=("current","reviewed","archived")
def native(home,out,mode):
    here=home/"integrations/20261130/context-inspector";result={"ddl_reads":[],"database_schemas":[],"mode":mode}
    def capture_open(event,details):
        if event!="open" or not isinstance(details[0],str) or not details[0].endswith("transactional_events.sql"):return
        path=Path(details[0]).resolve()
        f=sys._getframe(1);origin=None
        while f:
            if f.f_code.co_name=="prepare_checkpoint":origin="prepare_checkpoint";break
            if f.f_code.co_name=="check_base":origin="check_base";break
            f=f.f_back
        if origin and path.is_relative_to(home):result["ddl_reads"].append(dict(path=path.relative_to(home).as_posix(),purpose=origin))
    def inspect_frame(frame,event,value):
        if event!="return" or frame.f_code.co_name!="prepare_checkpoint" or value is None:return
        admin=frame.f_locals.get("db") or frame.f_locals["env"]["authority"]["db"]
        cols=admin.execute("select column_name from information_schema.columns where table_schema='eaief_audit' and table_name='marker' order by ordinal_position").fetchall()
        routines=admin.execute("select routine_name from information_schema.routines where routine_schema='eaief_audit' order by routine_name").fetchall()
        result["database_schemas"].append(dict(columns=[c[0] for c in cols],routines=[c[0] for c in routines]))
    api=runpy.run_path(str(here/"workspace.py"))
    sys.addaudithook(capture_open);sys.setprofile(inspect_frame)
    try:
        with TemporaryDirectory(dir=home) as scratch:
            work=Path(scratch)
            if mode=="archived":
                archived=runpy.run_path(str(here/"archived_resource.py"))
                with archived["running"](work/"protected.session") as views:result["views"]=sorted(views)
            else:
                with api["running"](work,api["defaults"](),reviewed=mode=="reviewed") as (state,_,space,_):
                    result["views"]=sorted(space.views)
    except Exception as exc:
        result["runtime_failure"]={"type":type(exc).__name__,"message":str(exc)}
    finally:sys.setprofile(None)
    save(out/(mode+".json"),result)

def run(ver,attempt):
    release,pkg=paths(ver);out=release/"actual-audit-ddl"/attempt;out.mkdir(parents=True)
    save(out/"protocol.json",dict(candidate=ref(pkg),revision="CR-F2-005",registered_at=now(),driver=ref(SELF),modes=MODES,
        expected={"current":"current native payload deadline and disposal routine","reviewed":"whether the original DDL is actually executed by the reviewed-component combination","archived":"whether the unchanged W12-T08 archived source workspace materializes its original DDL"},
        oracle="Record direct source read during prepare_checkpoint and query live public pg_catalog before delivery. Compare live marker columns and routines with both shipped SQL files."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    def fire(mode):
        with TemporaryDirectory(prefix="ddlmode-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
            tt=str(Path(gettempdir()).resolve())
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out,mode],cwd=ROOT,env={**os.environ,"TMP":tt,"TEMP":tt},capture_output=True,timeout=600)
            (out/(mode+".log")).write_bytes(p.stdout+p.stderr)
            return p.returncode
    with ThreadPoolExecutor(2) as pool:codes=dict(zip(MODES,pool.map(fire,MODES)))
    observed={m:read(out/(m+".json")) for m in MODES}
    summary={m:dict(ready="runtime_failure" not in row,observed_schemas=len(row["database_schemas"]),
        native_schema=["current" if "payload_expires_at" in o["columns"] else "historical" for o in row["database_schemas"]]) for m,row in observed.items()}
    save(out/"execution.json",dict(candidate=ref(pkg),registered=ref(out/"protocol.json"),started_at=start,ended_at=now(),summary=summary,codes=codes,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not any(codes.values())
if __name__=="__main__":
    if sys.argv[1]=="worker":native(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:run(*sys.argv[1:])

