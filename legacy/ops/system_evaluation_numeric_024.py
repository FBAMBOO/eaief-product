"""Retry the identical 126 numeric jobs with a working directory accessible to restricted PostgreSQL."""
from pathlib import Path
from tempfile import TemporaryDirectory,gettempdir
from types import SimpleNamespace
import shutil
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_business_recovery_024 as earlier
original=earlier.original
f=original.f


def run():
    base=original.area("numeric");last=base/"recovery-002";out=base/"recovery-003";out.mkdir()
    old=f.read(last/"protocol.json");source=last/"cwd-probe.json"
    assert [(r["cwd"],r["code"]) for r in f.read(source)["observations"]]==[("package_child",1),("temp_root",0)]
    shutil.copyfile(last/"jobs.json",out/"jobs.json")
    plan=dict(old,previous=f.ref(last/"protocol.json"),failed_rows=f.ref(last/"result.json"),diagnostic=f.ref(source),registered_at=f.now(),
              driver=f.ref(Path(__file__).resolve()),retained_evaluator=f.ref(Path(earlier.__file__).resolve()),
              correction="Keep separate synthetic input files for each task; launch the staged CLI by absolute pathname from the existing user TEMP. The Windows restricted initdb token can traverse that working directory. All 126 original task/variant/seed criteria are unchanged.")
    original.once(out/"protocol.json",plan)
    def invoke(argv,**kwargs):
        return subprocess.run(argv,**dict(kwargs,cwd=Path(gettempdir()).resolve()))
    earlier.subprocess=SimpleNamespace(run=invoke)
    start=f.now()
    with TemporaryDirectory(prefix="eaief-024-numeric-",ignore_cleanup_errors=True) as t:
        work=Path(t).resolve();home=work/"app";home.mkdir()
        f.candidate_env.CANDIDATE=original.current.PKG;f.candidate_env.stage(home,"trial")
        data=earlier.numeric(home,out,work)
    original.once(out/"execution.json",dict(start=start,end=f.now(),candidate=plan["candidate"]))
    original.once(out/"result.json",dict(candidate=plan["candidate"],protocol=f.ref(out/"protocol.json"),execution=f.ref(out/"execution.json"),**data))


if __name__=="__main__":run()
