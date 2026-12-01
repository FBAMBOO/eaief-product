"""Run the established two-regime comparison on the release that follows 031."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_gate_031 as gate
from system_choice_operations_025 import freeze,trial

ORIGINAL = gate.AREA
AREA = trial.BASE/"remediation-032/gate"
ZIP = trial.BASE/"release-032/candidate/EAIEF-REF.zip"
SELF = Path(__file__).resolve()


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    prior = ORIGINAL/"registration.json"
    plan = gate.reference.read(prior)
    impact = gate.reference.read(ZIP.parent.parent/"impact.json")
    assert plan["candidate"] == impact["parent"] and trial.pin(ZIP) == impact["candidate"]
    for field in ("driver","source_execution","native_driver","public_metadata","source_builder"):
        pin = plan[field]
        assert trial.pin(trial.ROOT/pin["path"]) == pin
    public = gate.reference.read(trial.ROOT/plan["public_metadata"]["path"])
    assert len(public) == 24 and plan["denominator"] == 288
    freeze(AREA/"public-task-metadata.json",public)
    for mode in gate.reference.MODES:
        (AREA/mode).mkdir(exist_ok=True)
    reg = AREA/"registration.json"
    pin_self = trial.pin(SELF)
    freeze(reg,dict(plan,registered_at=gate.reference.read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        parent_protocol=trial.pin(prior),previous_gate=trial.pin(ORIGINAL/"end.json"),candidate=trial.pin(ZIP),
        driver=pin_self,shared_driver=trial.pin(Path(gate.__file__).resolve()),public_metadata=trial.pin(AREA/"public-task-metadata.json"),
        method="Replay the exact original 288 keys with the newly sealed archive. Preserve native execution, source SQL, input, budget, options, model and inference settings. Apply the frozen original decision standard separately to fixed and free budgets."))
    return reg,public


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        gate.reference.AREA=AREA
        gate.reference.ZIP=ZIP
        gate.reference.worker(sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]))
    else:
        gate.AREA,gate.ZIP,gate.SELF,gate.register=AREA,ZIP,SELF,register
        gate.run()
