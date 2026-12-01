"""Compare two admitted local weights through the identical, sealed structured-choice endpoint."""
from contextlib import contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial
from system_choice_operations_025 import freeze
import verify_system_blind_run_025 as native

BASE=trial.BASE/"remediation-025/model-size"
PANEL=BASE/"blind"
OUT=BASE/"native"
PREVIOUS=trial.BASE/"evaluation/weight-comparison-024"
SUPPLY=trial.BASE/"evaluation/model-supply-1p5-001/receipt.json"
ARMS=("Qwen2.5-0.5B","Qwen2.5-1.5B")


def read(p):return json.loads(p.read_bytes())


def method():
    OUT.mkdir(parents=True,exist_ok=True)
    p=OUT/"method.json"
    freeze(p,dict(registered_at=read(p)["registered_at"] if p.exists() else trial.stamp(),
        candidate=trial.pin(trial.ZIP),runner=trial.pin(Path(__file__).resolve()),worker=trial.pin(Path(native.__file__).resolve()),
        arm_order=list(ARMS),supply=trial.pin(SUPPLY),weight_pins=read(PREVIOUS/"registration.json")["weights"],
        panel="27 genuinely fresh, independently authored synthetic cases, 9 per stratum, balanced A/B/C. No trial worker can open the custody directory. Seal all predictions and withdrawals before separate scoring.",
        controls="One sequential model process, 2 native CPU/prompt threads, context 1024 including 2 reserved output tokens. Seed 42, temperature 0, original ABC grammar, same public records, order shuffled from IDs using seed 50317. One prediction per arm, no retry of errors. Always record wrong, missing, truncated and refused observations.",
        requirement="Complete 27 paired receipts with identical token IDs and zero post-withdrawal sends. Stratified case bootstrap 10000, seed 9246, linear 2.5/97.5 percentiles. Broad superiority requires positive lower bound, no stratum decline, positive gain in at least two strata. Insufficient quality retains default. Show per-stratum gains/losses, latency, actual native prompt/generation times and tokens, process CPU seconds and peak memory. No elapsed-time speedup required for quality.",
        effects="A weight comparison of advisory outcomes in a local synthetic setting. Its result does not amend the existing weight registration."))
    return p


def child_metrics():
    command=(f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={os.getpid()} AND Name='llama-server.exe'\" "
             "| Select-Object ProcessId,UserModeTime,KernelModeTime,PeakWorkingSetSize,WorkingSetSize | ConvertTo-Json -Compress")
    response=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",command],capture_output=True,check=True)
    measurement=json.loads(response.stdout)
    assert isinstance(measurement,dict) and measurement["ProcessId"]
    return {k:int(v) for k,v in measurement.items()}


def worker(home,arm):
    native.RUN=OUT/arm
    native.PANEL=PANEL
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import native_model
    builtin=native_model.LocalModel
    weights=read(SUPPLY);large=arm==ARMS[1]
    check_inputs=home/".runtime/verified"
    if large:
        check_inputs=home/"trial-admission"
        for source,relative in [(home/".runtime/verified/E3/supply/evidence/native/release-sources.json","E3/supply/evidence/native/release-sources.json"),
                                (PREVIOUS/"trial-weight-registration.json","E2/context/evidence/prereg.json")]:
            target=check_inputs/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)

    class MeasuredLocalModel(builtin):
        def __init__(self,inputs,runtime,stock):
            super().__init__(check_inputs,runtime,Path(weights["cached"]) if large else stock)
        @contextmanager
        def server(self):
            with super().server() as inference:
                before=child_metrics()
                try:
                    yield inference
                finally:
                    after=child_metrics();assert before["ProcessId"]==after["ProcessId"]
                    freeze(native.RUN/"resources.json",dict(model=self.weights_sha256,bytes=self.weights.stat().st_size,
                        before=before,after=after,native_cpu_seconds=sum(after[k]-before[k] for k in ("UserModeTime","KernelModeTime"))/1e7,
                        peak_working_set_bytes=after["PeakWorkingSetSize"]*1024,host_logical_processors=os.cpu_count(),
                        cpu_threads=2,prompt_threads=2,concurrent_model_servers_in_trial=1))
    native_model.LocalModel=MeasuredLocalModel
    native.worker(home,"025")


def run():
    m=method();spec=read(m);public=PANEL/"questions.json";commit=PANEL/"commitment.json"
    questions=read(public)
    from collections import Counter
    assert len(questions)==len({q["id"] for q in questions})==27 and sorted(Counter(q["stratum"] for q in questions).values())==[9,9,9]
    assert all(set(q)>={"id","stratum","record","question","options"} and not ({"correct","expected","answer"}&set(q)) for q in questions)
    previous=read(PREVIOUS/"registration.json")
    assert trial.pin(trial.ROOT/previous["runtime"]["path"])==previous["runtime"]
    assert trial.pin(PREVIOUS/"trial-weight-registration.json")==previous["new_weight_registration"]
    paths=(native.MODEL,Path(read(SUPPLY)["cached"]))
    for arm,weight in zip(ARMS,paths):
        with weight.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==spec["weight_pins"][arm]
    registration=OUT/"registration.json"
    freeze(registration,dict(registered_at=read(registration)["registered_at"] if registration.exists() else trial.stamp(),
        method=trial.pin(m),candidate=trial.pin(trial.ZIP),public=trial.pin(public),commitment=trial.pin(commit),
        supply_registration=previous["new_weight_registration"],runtime=previous["runtime"],weights=spec["weight_pins"]))
    for arm in ARMS:
        folder=OUT/arm;folder.mkdir(exist_ok=True);(folder/"raw").mkdir(exist_ok=True)
        ar=folder/"registration.json"
        freeze(ar,dict(candidates={"025":trial.pin(trial.ZIP)},weights=spec["weight_pins"][arm],public=trial.pin(public),trial=trial.pin(registration)))
        if (folder/"seal.json").exists():continue
        assert not list((folder/"raw").glob("*.json")), "partial prediction set must remain sealed separately"
        started=trial.stamp()
        with TemporaryDirectory(prefix="eaief-weight-025-",ignore_cleanup_errors=True) as scratch:
            home=Path(scratch).resolve();native.candidate_env.CANDIDATE=trial.ZIP;native.candidate_env.stage(home,"trial")
            shutil.copyfile(public,home/"public.json")
            proc=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,arm],cwd=home,capture_output=True)
            (folder/"execution.log").write_bytes(proc.stdout+proc.stderr)
            proc.check_returncode()
        records=[trial.pin(f) for f in sorted((folder/"raw").glob("*.json"))]
        assert len(records)==27
        freeze(folder/"seal.json",dict(arm=arm,started=started,ended=trial.stamp(),raw=records,resources=trial.pin(folder/"resources.json"),registration=trial.pin(ar)))
    end=OUT/"sealed.json"
    freeze(end,dict(sealed_at=read(end)["sealed_at"] if end.exists() else trial.stamp(),registration=trial.pin(registration),
                    arms={a:trial.pin(OUT/a/"seal.json") for a in ARMS}))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    elif sys.argv[1:2]==["register"]:method()
    else:run()
