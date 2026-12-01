"""Run 037 on the original 24-task, three-seed, two-arm, two-budget qualification population."""
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_reference_gate_035 import previous,trial,checked,freeze,read,ref

AREA=trial.BASE/"remediation-037/gate"
ZIP=trial.BASE/"release-037/candidate/EAIEF-REF.zip"
PRIOR=trial.BASE/"remediation-035/gate"


def register():
    prior=read(PRIOR/"registration.json");impact=read(ZIP.parent.parent/"impact.json")
    assert impact["candidate"]==ref(ZIP) and impact["parent"]==prior["candidate"]
    for m in previous.gate.reference.MODES:(AREA/m).mkdir(parents=True,exist_ok=True)
    tasks=read(checked(prior["public_metadata"]));public=AREA/"public-task-metadata.json";freeze(public,tasks)
    reg=AREA/"registration.json"
    freeze(reg,dict(prior,candidate=ref(ZIP),driver=ref(Path(__file__).resolve()),development=impact["development"],
        registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),public_metadata=ref(public),
        parent_protocol=ref(PRIOR/"registration.json"),previous_gate=ref(PRIOR/"end.json"),installation_change=ref(ZIP.parent.parent/"impact.json"),
        scope=impact["disposition"],method="Rebuild every native grant, SQL, source and request from the original protocol. Preserve all 24 tasks, three seeds, both budgets and frozen cluster margin. Assessed candidate remains isolated."))
    return reg,tasks


if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]=previous.PROFILE
    driver=previous.gate
    if sys.argv[1:2]==["worker"]:
        mode,home,lane=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4])
        sys.path.insert(0,str(home/"tests/context"))
        import native_model
        with ZipFile(ZIP) as z:assert Path(native_model.__file__).read_bytes()==z.read("tests/context/native_model.py")
        driver.reference.AREA,driver.reference.ZIP=AREA,ZIP
        driver.reference.worker(mode,home,lane)
    else:
        driver.AREA,driver.ZIP,driver.SELF,driver.register=AREA,ZIP,Path(__file__).resolve(),register
        driver.run()
