"""Run the 035 product with one separately registered 7B CPU receiver on the frozen two-arm task gate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_gate_031 as gate
from system_weight_panel_025 import child_metrics
from system_choice_operations_025 import freeze,trial
from system_capability_supply_037 import AREA,DIGEST,SIZE,SUPPLY,WEIGHT,file_hash,read

GATE=AREA/"gate"
ZIP=trial.BASE/"release-035/candidate/EAIEF-REF.zip"
PARENT=trial.BASE/"remediation-035/gate"
DESCRIPTOR=AREA/"trial-weight-registration.json"
HOST="tests/context/native_model.py"
THREADS=8


def register():
    receipt=SUPPLY/"receipt.json"
    supply=read(receipt)
    assert supply["sha256"]==DIGEST==file_hash(WEIGHT) and supply["bytes"]==WEIGHT.stat().st_size==SIZE
    assert supply["license"]=="Apache-2.0"
    parent=PARENT/"registration.json"
    plan=read(parent)
    assert plan["candidate"]==trial.pin(ZIP)==read(PARENT/"end.json")["candidate"]
    assert plan["denominator"]==288 and plan["seeds"]==[42,43,44]
    with ZipFile(ZIP) as package:
        host=sha256(package.read(HOST)).hexdigest()
    freeze(DESCRIPTOR,dict(assets=dict(weights=DIGEST),bytes=SIZE,license=supply["license"],source=trial.pin(receipt),
        candidate=trial.pin(ZIP),model="Qwen2.5-7B-Instruct Q3_K_M",native_host_member=host,
        cpu_threads=THREADS,batch_threads=THREADS,parallel_receivers=1,input_plus_output_tokens=1024,output_tokens=2,
        external_usd_limit=0,adapter=trial.pin(Path(__file__).resolve()),scope="Separate licensed weight and bounded CPU resource profile for the isolated 035 reference host."))
    for mode in gate.reference.MODES:
        (GATE/mode).mkdir(parents=True,exist_ok=True)
    tasks=read(trial.ROOT/plan["public_metadata"]["path"])
    metadata=GATE/"public-task-metadata.json"
    freeze(metadata,tasks)
    reg=GATE/"registration.json"
    freeze(reg,dict(plan,candidate=trial.pin(ZIP),registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        driver=trial.pin(Path(__file__).resolve()),descriptor=trial.pin(DESCRIPTOR),research_model_sha256=DIGEST,
        research_scope="TRIAL-I-MODEL",weight_supply=trial.pin(receipt),registered_license=supply["license"],
        maximum_concurrent_models=1,public_metadata=trial.pin(metadata),parent_protocol=trial.pin(parent),
        previous_gate=trial.pin(PARENT/"end.json"),control_fields=["temperature","stop","grammar","seed","cache_prompt","n_predict"],
        method="Same single Qwen2.5-7B Q3_K_M receiver and CPU profile for both arms and budgets. Reconstruct every original product input and authorized call via the ZIP. All 288 keys, original paired 24-task bootstrap and lower limit -0.05 in each regime. No model substitution inside the original 0.5B object."))
    return reg,tasks


def bind_host(home,resource_dir=None):
    """Install the fixed research asset binding inside an isolated worker and retain product host controls."""
    home=Path(home).resolve()
    sys.path.insert(0,str(home/"tests/context"))
    import native_model
    desc=read(DESCRIPTOR)
    assert Path(native_model.__file__).resolve()==home/HOST and file_hash(home/HOST)==desc["native_host_member"]
    assert desc["assets"]["weights"]==DIGEST and desc["cpu_threads"]==desc["batch_threads"]==THREADS
    ordinary=native_model.LocalModel
    controls=native_model.subprocess

    class CPULaunch:
        def __getattr__(self,key):
            return getattr(controls,key)

        def Popen(self,args,**kwargs):
            if Path(args[0]).name=="llama-server.exe":
                args=list(args)
                assert Path(args[args.index("-m")+1]).samefile(WEIGHT)
                for switch in ("-t","-tb"):
                    i=args.index(switch)+1
                    assert args[i]=="2"
                    args[i]=str(THREADS)
            return controls.Popen(args,**kwargs)

    class TrialModel(ordinary):
        def __init__(self,inputs,runtime,stock):
            assert stock.name in ("qwen2.5-0.5b-instruct-q4_k_m.gguf",WEIGHT.name)
            release=read(inputs/"E3/supply/evidence/native/release-sources.json")["llama"]
            self.pins={r["path"]:r["sha256"] for r in release["exe_files"]}
            assert all(file_hash(runtime/name)==pin for name,pin in self.pins.items())
            assert file_hash(WEIGHT)==DIGEST and WEIGHT.stat().st_size==SIZE
            self.runtime=runtime
            self.weights=WEIGHT
            self.weights_sha256=DIGEST
            self.cache={}

        @contextmanager
        def server(self,profile=None):
            assert profile in (None,"choice-1024-2")
            with super().server(profile="choice-1024-2") as infer:
                started=trial.stamp()
                before=child_metrics() if resource_dir else None
                try:
                    yield infer
                finally:
                    if resource_dir:
                        after=child_metrics()
                        assert before["ProcessId"]==after["ProcessId"]
                        path=resource_dir/("resources-"+started.replace(":","-")+".json")
                        freeze(path,dict(started=started,finished=trial.stamp(),before=before,after=after,
                            model=DIGEST,cpu_threads=THREADS,cpu_seconds=sum(after[k]-before[k] for k in ("UserModeTime","KernelModeTime"))/1e7,
                            peak_working_set_bytes=after["PeakWorkingSetSize"]*1024))

    native_model.subprocess=CPULaunch()
    native_model.LocalModel=TrialModel
    return TrialModel


def one_lane(max_workers):
    assert max_workers==3
    return ThreadPoolExecutor(max_workers=1)


if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    if sys.argv[1:2]==["worker"]:
        mode,home,lane=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4])
        bind_host(home,GATE/mode)
        gate.reference.AREA,gate.reference.ZIP=GATE,ZIP
        gate.reference.worker(mode,home,lane)
    else:
        gate.AREA,gate.ZIP,gate.SELF,gate.register=GATE,ZIP,Path(__file__).resolve(),register
        gate.ThreadPoolExecutor=one_lane
        gate.run()
