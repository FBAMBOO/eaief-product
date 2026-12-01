"""Replay the registered 41 historical grants and withdrawals against the isolated 037 package."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_framed_choice_033 as native
from verify_system_reuse import checked,read,ref

AREA=native.trial.BASE/"remediation-037/historical-admission"
ZIP=native.trial.BASE/"release-037/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()


def register():
    prior=ref(native.trial.BASE/"remediation-034/historical-admission/end.json")
    prior_plan=read(checked(read(checked(prior))["registration"]))
    inputs=checked(prior_plan["public"])
    assert len(read(inputs))==41
    impact=ref(ZIP.parent.parent/"impact.json")
    assert read(checked(impact))["candidate"]==ref(ZIP)
    AREA.mkdir(parents=True,exist_ok=True)
    native.freeze(AREA/"public.json",read(inputs))
    assert (AREA/"public.json").read_bytes()==inputs.read_bytes()
    p=AREA/"registration.json"
    return native.freeze(p,dict(registered_at=read(p)["registered_at"] if p.exists() else native.trial.stamp(),
        candidate=ref(ZIP),parent=prior,public=ref(AREA/"public.json"),impact=impact,driver=ref(SELF),
        worker=ref(Path(native.__file__).resolve()),scope="Reissue every historical key at the exact original budget and natural refusal boundary, followed by same-actor consent withdrawal. Retain source, native-body, receiver and decision evidence."))


if __name__=="__main__":
    native.DEST,native.ZIP,native.SELF,native.register=AREA,ZIP,SELF,register
    if sys.argv[1:2]==["worker"]:native.worker(Path(sys.argv[2]).resolve())
    else:print(native.run())
