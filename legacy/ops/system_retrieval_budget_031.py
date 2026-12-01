"""Re-run the published budget boundary panel and original long requests on the new renderer."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_budget_029 as long_cases
import verify_system_budget_run_029 as boundary
from system_retrieval_gate_031 import ZIP,trial,freeze,reference

AREA=trial.BASE/"remediation-031/budget"
SELF=Path(__file__).resolve()


def run():
    AREA.mkdir(parents=True,exist_ok=True)
    reg=AREA/"registration.json"
    original=reference.read(boundary.RUN/"registration.json")
    freeze(reg,dict(registered_at=reference.read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        driver=trial.pin(SELF),workers=[trial.pin(Path(m.__file__).resolve()) for m in (boundary,long_cases)],
        public=original["public"],weights=original["weights"],archives={"031":trial.pin(ZIP)},
        prior=[trial.pin(boundary.RUN/"029.json"),trial.pin(long_cases.OUT/"budget-replay.json")],
        method="Replay all 12 prior exact-boundary documents and the 9 original-budget/ordinary/insufficient-budget control requests. Record actual native input, complete source, send, refusal, and subsequent withdrawal for each. Report any loss of previously admitted requests."))
    end=AREA/"end.json"
    if end.exists():
        proof=reference.read(end)
        for pin in proof["raw"]:assert trial.pin(trial.ROOT/pin["path"])==pin
        return trial.pin(end)
    (AREA/"raw").mkdir(exist_ok=True)
    start=trial.stamp()
    for group in ("boundary","original"):
        done=AREA/(group+"-done.json")
        if done.exists():continue
        with TemporaryDirectory(prefix="budget031-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve()
            boundary.candidate_env.CANDIDATE=ZIP;boundary.candidate_env.stage(home,"trial")
            shutil.copyfile(trial.ROOT/original["public"]["path"],home/"public.json")
            proc=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",group,home],cwd=home,capture_output=True)
            (AREA/(group+".log")).write_bytes(proc.stdout+proc.stderr)
            proc.check_returncode()
        freeze(done,dict(finished=trial.stamp(),registration=trial.pin(reg)))
    rows=sorted((AREA/"raw").glob("*.json"))+sorted((AREA/"031").glob("*.json"))
    assert len(rows)==21
    freeze(end,dict(registration=trial.pin(reg),started=start,finished=trial.stamp(),raw=[trial.pin(p) for p in rows]))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        group,home=sys.argv[2],Path(sys.argv[3])
        if group=="boundary":
            boundary.RUN=AREA
            boundary.worker(home,"031")
        else:
            assert group=="original"
            long_cases.OUT=AREA
            long_cases.worker(home,"031")
    else:
        print(run())
