"""Run both frozen original regimes on the exact 036/7B archive under the sole 7B receiver."""
from pathlib import Path
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_capability_gate_037 as cap
from study_order_capability_040 import AREA,ARCHIVES
ZIP=ARCHIVES["036"]
REL=ZIP.parent.parent

GATE=AREA/"gate"
SELF=Path(__file__).resolve()
DESCRIPTOR=AREA/"trial-weight-registration.json"

def register():
    grade=cap.read(AREA/"development/review.json");impact=cap.read(REL/"impact.json")
    assert grade["eligible"]==all(grade["criteria"].values()) and grade["subject"]==cap.trial.pin(DESCRIPTOR)
    old=cap.read(cap.GATE/"registration.json");oldend=cap.read(cap.GATE/"end.json")
    assert oldend["candidate"]==impact["parent"] and old["descriptor"]==cap.trial.pin(cap.DESCRIPTOR)
    assert cap.read(DESCRIPTOR)["candidate"]==impact["candidate"]==cap.trial.pin(ZIP)
    for m in cap.gate.reference.MODES:(GATE/m).mkdir(parents=True,exist_ok=True)
    public=cap.read(cap.trial.ROOT/old["public_metadata"]["path"]);p=GATE/"public-task-metadata.json";cap.freeze(p,public)
    reg=GATE/"registration.json"
    cap.freeze(reg,dict(old,registered_at=cap.read(reg)["registered_at"] if reg.exists() else cap.trial.stamp(),candidate=cap.trial.pin(ZIP),
        driver=cap.trial.pin(SELF),public_metadata=cap.trial.pin(p),parent_protocol=oldend["registration"],previous_gate=cap.trial.pin(cap.GATE/"end.json"),
        descriptor=cap.trial.pin(DESCRIPTOR),parent_035_7b=cap.trial.pin(cap.GATE/"end.json"),development=cap.trial.pin(AREA/"development/review.json"),
        scope="QUALIFICATION" if grade["eligible"] else "DIAGNOSTIC_REPLAY_ONLY",development_eligible=grade["eligible"],
        scorer=cap.trial.pin(SELF.with_name("verify_order_capability_gate_040.py")),
        method="Single registered 036/7B research rendering on 7B. Re-run all 288 original package requests. No retrieval/control and frozen 1,024/2 constraints, SQL corpus, gold, keys, seeds and bootstrap unchanged. Serial 8-thread native CPU receiver."))
    return reg,public

if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    d=cap.gate
    if sys.argv[1:2]==["worker"]:
        mode,home,lane=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]);cap.DESCRIPTOR=DESCRIPTOR
        cap.bind_host(home,GATE/mode);d.reference.AREA,d.reference.ZIP=GATE,ZIP
        d.reference.worker(mode,home,lane)
    else:
        d.AREA,d.ZIP,d.SELF,d.register,d.ThreadPoolExecutor=GATE,ZIP,SELF,register,cap.one_lane
        d.run()

