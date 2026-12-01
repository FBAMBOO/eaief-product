"""Apply the original work-order routes to model outputs observed on the same reference build."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_action_trial as actions
import system_transfer_t05 as transfer
from reference_dispatch import decode,encoded,read,ref,require


def run():
    d=actions.d
    original=ref(actions.OUT/"registration.json")
    matrix=d.RUN/"evaluation/decision-matrix-fixed-016-r2"
    result=read(ref(matrix/"result.json"))
    candidate=read(result["protocol"])["candidate"]
    ledger=read(decode((d.QUEUE/"current.json").read_bytes())["ledger"])
    require(candidate==ledger["reference_candidate"] and result["measurements"]==1008,"Different measurement subject")
    out=d.RUN/"actions/current-016-r2"
    out.mkdir(exist_ok=True)
    register=out/"registration.json"
    plan=read(original)
    plan.update(candidate=candidate,dataset=result["protocol"],runner=ref(Path(__file__).resolve()),original_protocol=original,
                route_runner=ref(Path(actions.__file__)),transfer_runner=ref(Path(transfer.__file__)),
                created_at=decode(register.read_bytes())["created_at"] if register.exists() else d.stamp())
    d.frozen_file(register,encoded(plan))
    actions.OUT,actions.MATRIX=out,matrix
    actions.register=lambda:read(ref(register))
    if not (out/"run-001/end.json").is_file():
        actions.run()
    if not (out/"T05/end.json").is_file():
        transfer.run()
    print(out)


if __name__=="__main__":
    run()
