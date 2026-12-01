"""Measure the independently admitted 1.5B model on the original 033 noninferiority comparison."""
from contextlib import contextmanager
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_gate_031 as gate
import system_weight_panel_025 as supply
from system_choice_operations_025 import freeze,trial

BASE=trial.BASE/"remediation-033"
AREA=BASE/"model-1p5/gate"
ZIP=trial.BASE/"release-033/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()
DESCRIPTOR=supply.PREVIOUS/"trial-weight-registration.json"
read=gate.reference.read


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    reg=AREA/"registration.json"
    previous=BASE/"gate/registration.json";previous_end=BASE/"gate/end.json"
    plan=read(previous)
    assert plan["candidate"]==trial.pin(ZIP)==read(previous_end)["candidate"]
    receipt=read(supply.SUPPLY);weights=Path(receipt["cached"]);desc=read(DESCRIPTOR)
    with weights.open("rb") as w:actual=file_digest(w,"sha256").hexdigest()
    assert actual==desc["assets"]["weights"]==receipt["expected_sha256"]
    assert weights.stat().st_size==receipt["expected_bytes"]==desc["bytes"] and receipt["license"]=="Apache-2.0"
    supply_receipt=supply.SUPPLY.parent/"supply-admission-receipt.json"
    assert read(supply_receipt)["sha256"]==actual
    prev=read(supply.PREVIOUS/"registration.json")
    assert prev["new_weight_registration"]==trial.pin(DESCRIPTOR)
    public=read(trial.ROOT/plan["public_metadata"]["path"])
    assert len(public)==24 and plan["denominator"]==288
    freeze(AREA/"public-task-metadata.json",public)
    for mode in gate.reference.MODES:(AREA/mode).mkdir(exist_ok=True)
    freeze(reg,dict(plan,registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        parent_protocol=trial.pin(previous),previous_gate=trial.pin(previous_end),public_metadata=trial.pin(AREA/"public-task-metadata.json"),
        driver=trial.pin(SELF),shared_driver=trial.pin(Path(gate.__file__)),cost_observer=trial.pin(Path(supply.__file__)),
        research_scope="TRIAL-I-MODEL",research_model="Qwen2.5-1.5B-Instruct Q4_K_M",research_model_sha256=actual,
        research_model_bytes=weights.stat().st_size,runtime=prev["runtime"],descriptor=trial.pin(DESCRIPTOR),weight_supply=trial.pin(supply.SUPPLY),
        asset_admission=trial.pin(supply_receipt),registered_license=receipt["license"],external_usd_limit=0,
        method="Both arms and both regimes use the same local 1.5B weight. Regenerate the original frozen SQL sources, options, requests, grants and native controls of sealed 033. Exactly 24 tasks x 3 original seeds x 2 arms x 2 regimes. Keep one completion with max 2 generated tokens and 1024 total, original -5 percentage point margin and original task-cluster bootstrap. Score errors, missing, truncated and refusals as incorrect. Bind resource and native timing evidence. Confirm with a fresh independently controlled holdout only if both regime lower limits meet the existing margin; supersedes no 0.5B record."))
    return reg,public


def worker(mode,home,index):
    plan=read(AREA/"registration.json")
    assert plan["driver"]==trial.pin(SELF) and plan["candidate"]==trial.pin(ZIP)
    assert plan["descriptor"]==trial.pin(DESCRIPTOR) and plan["weight_supply"]==trial.pin(supply.SUPPLY)
    weight=Path(read(supply.SUPPLY)["cached"]);verified=home/".runtime/verified"
    check=home/f"weight-1p5-{mode}-{index}"
    for source,relative in ((verified/"E3/supply/evidence/native/release-sources.json","E3/supply/evidence/native/release-sources.json"),
                            (DESCRIPTOR,"E2/context/evidence/prereg.json")):
        dest=check/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,dest)
    sys.path.insert(0,str(home/"tests/context"))
    import native_model
    ordinary=native_model.LocalModel

    class TrialModel(ordinary):
        def __init__(self,inputs,runtime,stock):
            assert inputs==verified and stock.name=="qwen2.5-0.5b-instruct-q4_k_m.gguf"
            super().__init__(check,runtime,weight)
            assert self.weights_sha256==plan["research_model_sha256"]

        @contextmanager
        def server(self):
            with super().server() as infer:
                start=trial.stamp();before=supply.child_metrics()
                try:yield infer
                finally:
                    after=supply.child_metrics();assert before["ProcessId"]==after["ProcessId"]
                    cpu=sum(after[k]-before[k] for k in ("KernelModeTime","UserModeTime"))/1e7
                    path=AREA/mode/(f"resources-{index}-"+start.replace(":","-")+".json")
                    freeze(path,dict(mode=mode,worker=index,started=start,finished=trial.stamp(),before=before,after=after,
                        model=self.weights_sha256,bytes=weight.stat().st_size,cpu_seconds=cpu,
                        peak_working_set_bytes=after["PeakWorkingSetSize"]*1024,native_threads=2,prompt_threads=2,
                        max_concurrent_model_servers=3,host_logical_processors=os.cpu_count()))

    native_model.LocalModel=TrialModel
    gate.reference.AREA,gate.reference.ZIP=AREA,ZIP
    gate.reference.worker(mode,home,index)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        worker(sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]))
    else:
        gate.AREA,gate.ZIP,gate.SELF,gate.register=AREA,ZIP,SELF,register
        gate.run()
        paths=sorted(AREA.glob("*/resources-*.json"))
        assert {(read(p)["mode"],read(p)["worker"]) for p in paths}=={(m,i) for m in gate.reference.MODES for i in range(3)}
        complete=AREA.parent/"measured-run.json"
        freeze(complete,dict(registration=trial.pin(AREA/"registration.json"),native=trial.pin(AREA/"end.json"),
            resources=[trial.pin(p) for p in paths]))
        print(trial.pin(complete))
