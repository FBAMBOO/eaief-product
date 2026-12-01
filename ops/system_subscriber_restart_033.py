"""Run the hook-equipped external restart fixture while importing the complete sealed 033 product."""
from importlib.util import module_from_spec,spec_from_file_location
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_subscriber_integration_033 import AREA,PACKAGE,RESTART,trial
from system_source_acceptance import now,read,ref,save


def exercise(home,validator,out):
    spec=spec_from_file_location("reports",home/"tests/subscriber_harness/reports.py")
    module=module_from_spec(spec)
    sys.modules["reports"]=module
    spec.loader.exec_module(module)
    assert Path(sys.modules["adapters.engineering"].__file__).resolve().is_relative_to(home)
    script=home/"tests/reference_revision/subscription_restart.py"
    sys.argv=[str(script),str(out),validator,str(PACKAGE)]
    runpy.run_path(str(script),run_name="__main__")


def run():
    area=AREA/"restart-correction"
    previous=sorted(area.glob("attempt-*/end.json"))
    if previous and read(previous[-1])["code"]==0:
        print(ref(previous[-1]))
        return
    folder=area/("attempt-%03d"%(len(list(area.glob("attempt-*")))+1))
    folder.mkdir(parents=True)
    reg=folder/"protocol.json"
    parent=AREA/"attempt-001"
    fixture=trial.ROOT/"tests/engineering/reports.py"
    assert b"observe_release" in fixture.read_bytes() and b"unexpected keyword argument 'observe_release'" in (parent/"restart.log").read_bytes()
    save(reg,dict(candidate=ref(PACKAGE),driver=ref(Path(__file__).resolve()),registered_at=now(),restart_driver=ref(RESTART),
         original=ref(parent/"protocol.json"),failed_subprocess=ref(parent/"restart.log"),fixture=ref(fixture),
         previous_attempts=[ref(p) for p in previous],dataset="SYNTHETIC",
         method="The packaged test fixture lacks the callback expected by the external sender interruption test. Load the hash-pinned callback-equipped external test fixture from a separate filename. Production modules and packaged assets stay inside the 033 stage. Check precommit interruption and lost reply with real recipient and publisher readbacks."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=PACKAGE
    start=now()
    with TemporaryDirectory(prefix="s033-res-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        staged=home/"tests/subscriber_harness/reports.py"
        staged.parent.mkdir()
        shutil.copyfile(fixture,staged)
        shutil.copyfile(RESTART,home/"tests/reference_revision/subscription_restart.py")
        proc=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,sys.executable,folder/"results"],
                            cwd=home,capture_output=True,timeout=900)
        (folder/"process.log").write_bytes(proc.stdout+proc.stderr)
    save(folder/"end.json",dict(candidate=ref(PACKAGE),registration=ref(reg),started_at=start,ended_at=now(),code=proc.returncode,
         raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f!=reg]))
    proc.check_returncode()
    print(ref(folder/"end.json"))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        exercise(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:
        run()
