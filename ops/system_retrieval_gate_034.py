"""Execute the unchanged 24-task two-budget qualification through the integrated literal host."""
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_gate_031 as gate
from system_choice_operations_025 import freeze,trial
from verify_system_reuse import checked,read,ref

AREA=trial.BASE/"remediation-034/gate"
ZIP=trial.BASE/"release-034/candidate/EAIEF-REF.zip"
PARENT=trial.BASE/"remediation-033/gate"
PROFILE="choice-1024-2"


def register():
    impact=read(ZIP.parent.parent/"impact.json")
    plan=read(PARENT/"registration.json")
    assert plan["candidate"]==impact["parent"] and ref(ZIP)==impact["candidate"]
    for member in ("sources","native_driver","public_metadata","source_builder"):
        assert member in plan
    tasks=read(checked(plan["public_metadata"]))
    AREA.mkdir(parents=True,exist_ok=True)
    for mode in gate.reference.MODES:
        (AREA/mode).mkdir(exist_ok=True)
    freeze(AREA/"public-task-metadata.json",tasks)
    protocol=AREA/"registration.json"
    freeze(protocol,dict(plan,registered_at=read(protocol)["registered_at"] if protocol.exists() else trial.stamp(),
        driver=ref(Path(__file__).resolve()),candidate=ref(ZIP),parent_protocol=ref(PARENT/"registration.json"),
        previous_gate=ref(PARENT/"end.json"),shared_driver=ref(Path(gate.__file__).resolve()),
        public_metadata=ref(AREA/"public-task-metadata.json"),host_profile=PROFILE,host_source=impact["host_source"],
        method="Run every original key through the staged ContextService and literal native tokenizer using the guarded choice receiver. Retain the 1024 total and 2 output authorization, compare both budgets against their original frozen task-cluster rule."))
    return protocol,tasks


if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]=PROFILE
    if sys.argv[1:2]==["worker"]:
        mode,home,lane=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4])
        sys.path.insert(0,str(home/"tests/context"))
        import native_model
        with ZipFile(ZIP) as z:
            assert Path(native_model.__file__).resolve()==home/"tests/context/native_model.py"
            assert Path(native_model.__file__).read_bytes()==z.read("tests/context/native_model.py")
        gate.reference.AREA,gate.reference.ZIP=AREA,ZIP
        gate.reference.worker(mode,home,lane)
    else:
        gate.AREA,gate.ZIP,gate.SELF,gate.register=AREA,ZIP,Path(__file__).resolve(),register
        gate.run()
