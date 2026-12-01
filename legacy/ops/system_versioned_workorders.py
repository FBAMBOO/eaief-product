"""Materialize the frozen model work-order choices on the active package and register the three original mappings."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_action_trial as actions
import system_transfer_t05 as transfer
from reference_dispatch import decode,encoded,read,ref,require
from system_trace_release import paths


def run(version):
    _,package=paths(version)
    d=actions.d
    original=ref(actions.OUT/"registration.json")
    matrix=d.RUN/("evaluation/decision-matrix-fixed-"+version)
    result=read(ref(matrix/"result.json"))
    ledger=read(decode((d.QUEUE/"current.json").read_bytes())["ledger"])
    candidate=ref(package)
    require(candidate==read(result["protocol"])["candidate"]==ledger["reference_candidate"] and result["measurements"]==1008,"Unbound reference matrix")
    out=d.RUN/("actions/current-"+version)
    out.mkdir(exist_ok=True)
    register=out/"registration.json"
    plan=read(original)
    plan.update(candidate=candidate,baseline_sha256=ledger["baseline"],dataset=result["protocol"],runner=ref(Path(__file__).resolve()),
                original_protocol=original,route_runner=ref(Path(actions.__file__)),transfer_runner=ref(Path(transfer.__file__)),
                created_at=read(ref(register))["created_at"] if register.is_file() else d.stamp())
    d.frozen_file(register,encoded(plan))
    actions.OUT,actions.MATRIX=out,matrix
    actions.register=lambda:read(ref(register))
    if not (out/"run-001/end.json").is_file():
        actions.run()
    if not (out/"T05/end.json").is_file():
        transfer.run()
    print(out)


if __name__=="__main__":
    run(sys.argv[1])

