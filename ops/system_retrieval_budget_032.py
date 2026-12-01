"""Repeat the published 21 admission, refusal and withdrawal checks for release 032."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_retrieval_budget_031 import boundary,long_cases
from system_retrieval_gate_032 import ZIP,gate,freeze,trial

AREA=trial.BASE/"remediation-032/budget"
SELF=Path(__file__).resolve()
VERSION="032"


def run():
    AREA.mkdir(parents=True,exist_ok=True)
    original=trial.BASE/"remediation-031/budget/registration.json"
    previous=gate.reference.read(original)
    reg=AREA/"registration.json"
    freeze(reg,dict(previous,registered_at=gate.reference.read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        parent_protocol=trial.pin(original),driver=trial.pin(SELF),archives={VERSION:trial.pin(ZIP)}))
    for pin in previous["workers"]+[previous["public"]]:
        assert pin==trial.pin(trial.ROOT/pin["path"])
    end=AREA/"end.json"
    if end.exists():
        for pin in gate.reference.read(end)["raw"]:
            assert trial.pin(trial.ROOT/pin["path"])==pin
        return trial.pin(end)
    (AREA/"raw").mkdir(exist_ok=True)
    start=trial.stamp()
    for group in ("boundary","original"):
        done=AREA/(group+"-done.json")
        if done.exists():continue
        with TemporaryDirectory(prefix="budget032-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve()
            boundary.candidate_env.CANDIDATE=ZIP
            boundary.candidate_env.stage(home,"trial")
            shutil.copyfile(trial.ROOT/previous["public"]["path"],home/"public.json")
            process=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",group,home],cwd=home,capture_output=True)
            (AREA/(group+".log")).write_bytes(process.stdout+process.stderr)
            process.check_returncode()
        freeze(done,dict(finished=trial.stamp(),registration=trial.pin(reg)))
    rows=sorted((AREA/"raw").glob("*.json"))+sorted((AREA/VERSION).glob("*.json"))
    assert len(rows)==21
    freeze(end,dict(registration=trial.pin(reg),started=start,finished=trial.stamp(),raw=[trial.pin(p) for p in rows]))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        group,home=sys.argv[2],Path(sys.argv[3])
        if group=="boundary":
            boundary.RUN=AREA
            boundary.worker(home,VERSION)
        else:
            assert group=="original"
            long_cases.OUT=AREA
            long_cases.worker(home,VERSION)
    else:
        print(run())
