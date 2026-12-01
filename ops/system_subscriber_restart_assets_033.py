"""Supply the historical dispatch receipt explicitly named by the isolated test sealer."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_subscriber_restart_033 as prior
from system_source_acceptance import now,read,ref,save


def run():
    folder=prior.AREA/"restart-correction/attempt-002"
    end=folder/"end.json"
    if end.exists():
        assert read(end)["code"]==0
        print(ref(end));return
    old=folder.parent/"attempt-001"
    spec=read(old/"protocol.json")
    assert read(old/"end.json")["code"]!=0
    dispatch="evidence/admission/project-development/dispatch/"
    with ZipFile(prior.PACKAGE) as z:
        pointer=json.loads(z.read(dispatch+"current.json"))["dispatch"]
        assert dispatch+pointer["path"] not in z.namelist()
    asset=prior.trial.ROOT/dispatch/pointer["path"]
    assert ref(asset)["sha256"]==pointer["sha256"] and pointer["path"].encode() in (old/"process.log").read_bytes()
    folder.mkdir(parents=True)
    reg=folder/"protocol.json"
    spec.update(driver=ref(Path(__file__).resolve()),registered_at=now(),prior_restart_driver=ref(Path(prior.__file__).resolve()),
                prior_failed=ref(old/"end.json"),required_dispatch=ref(asset),
                method="Repeat the same preregistered public restart cases using the external hook-enabled fixture and the hash-verified historical dispatch receipt named by the staged sealer. No production or historical approval records are edited.")
    save(reg,spec)
    sys.path.insert(0,str(prior.trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=prior.PACKAGE
    start=now()
    with TemporaryDirectory(prefix="s033-assets-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        fixture=home/"tests/subscriber_harness/reports.py";fixture.parent.mkdir()
        shutil.copyfile(prior.trial.ROOT/spec["fixture"]["path"],fixture)
        shutil.copyfile(prior.RESTART,home/"tests/reference_revision/subscription_restart.py")
        shutil.copyfile(asset,home/dispatch/pointer["path"])
        p=subprocess.run([prior.trial.SERVICE,"-I","-B","-X","utf8",Path(prior.__file__).resolve(),"worker",home,sys.executable,folder/"results"],
                         cwd=home,capture_output=True,timeout=900)
        (folder/"process.log").write_bytes(p.stdout+p.stderr)
    save(end,dict(candidate=ref(prior.PACKAGE),registration=ref(reg),started_at=start,ended_at=now(),code=p.returncode,
                  raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f!=reg]))
    p.check_returncode();print(ref(end))


if __name__=="__main__":
    run()
