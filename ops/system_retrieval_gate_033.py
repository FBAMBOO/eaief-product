"""Execute the archived gate and published compatibility panel on the integrated release."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_budget_032 as budget
import system_retrieval_gate_032 as original
from system_choice_operations_025 import freeze,trial

BASE=trial.BASE/"remediation-033"
ZIP=trial.BASE/"release-033/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()


def register():
    BASE.mkdir(exist_ok=True)
    freeze(BASE/"native-inputs.json",dict(candidate=trial.pin(ZIP),entry=trial.pin(SELF),
        original_driver=trial.pin(Path(original.__file__)),previous_gate=trial.pin(trial.BASE/"remediation-032/gate/end.json"),
        budget_driver=trial.pin(Path(budget.__file__)),previous_budget=trial.pin(trial.BASE/"remediation-032/budget/end.json")))


if __name__=="__main__":
    original.ORIGINAL=original.AREA
    original.AREA,original.ZIP,original.SELF=BASE/"gate",ZIP,SELF
    budget.AREA,budget.ZIP,budget.SELF,budget.VERSION=BASE/"budget",ZIP,SELF,"033"
    gate=original.gate
    gate.AREA,gate.ZIP,gate.SELF,gate.register=original.AREA,ZIP,SELF,original.register
    if sys.argv[1:2]==["worker"]:
        group,home=sys.argv[2],Path(sys.argv[3])
        if group in gate.reference.MODES:
            gate.reference.AREA,gate.reference.ZIP=gate.AREA,ZIP
            gate.reference.worker(group,home,int(sys.argv[4]))
        elif group=="boundary":
            budget.boundary.RUN=budget.AREA
            budget.boundary.worker(home,"033")
        elif group=="original":
            budget.long_cases.OUT=budget.AREA
            budget.long_cases.worker(home,"033")
        else:raise ValueError(group)
    else:
        run=sys.argv[1]
        register()
        if run=="gate":gate.run()
        elif run=="budget":print(budget.run())
        else:raise ValueError(run)
