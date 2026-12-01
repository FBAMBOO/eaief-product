"""Exercise authenticated historical workspace entry and native retirement without Python tracing."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import gettempdir,TemporaryDirectory
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def worker(home,out):
    api=runpy.run_path(str(home/"integrations/20261130/context-inspector/workspace.py"))
    trace={"started_at":now()}
    try:
        with TemporaryDirectory(prefix="reviewed-real-") as tmp:
            work=Path(tmp).resolve()
            with api["running"](work,api["defaults"](),reviewed=True) as (state,_,space,_):
                trace["views"]=sorted(space.views)
            trace["service_closed"]=True
        trace["private_root_removed"]=not work.exists()
    except Exception as e:
        trace["error"]=type(e).__name__;trace["traceback"]=traceback.format_exc()
    save(out/"observed.json",trace)
def run(ver):
    dest,pkg=paths(ver);out=dest/"reviewed-shutdown/run-001";out.mkdir(parents=True)
    save(out/"protocol.json",dict(candidate=ref(pkg),registered_at=now(),runner=ref(SELF),expected="Serve the nine historical views and close their original native private root without any profiler, retained frame dictionaries or optional observer."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="reviewed-harness-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial");tt=str(Path(gettempdir()).resolve())
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],cwd=ROOT,env={**os.environ,"TMP":tt,"TEMP":tt},capture_output=True,timeout=480)
        (out/"process.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(candidate=ref(pkg),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit=p.returncode,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
if __name__=="__main__":
    if sys.argv[1]=="worker":worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(sys.argv[1])

