"""Reinstall the 043 lifecycle candidate and regrade original and known identity decisions."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_claim_original_042 as ordinary
import run_claim_replay_042 as identity
import verify_claim_original_042 as ordinary_grade
import verify_claim_replay_042 as identity_grade
from package_claim_lifecycle_043 import AREA, PARENT
from system_choice_regression_025 import stamp
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

HERE=Path(__file__).resolve()


def verify(action):
    subject=ref(AREA/"subject.json")
    design=AREA/"history-protocol.json"
    protocol=immutable(design,dict(registered=read(design)["registered"] if design.exists() else stamp(),
        program=ref(HERE),subject=subject,archive=read(checked(subject))["candidate"],
        procedures=[ref(Path(m.__file__)) for m in (ordinary,identity,ordinary_grade,identity_grade)],
        original=ref(PARENT/"original-replay/001/independent-review.json"),
        identity=ref(PARENT/"identity-replay/001/independent-review.json"),
        expected="All 288 original and 576 historical identity deliveries on the new distribution. Verify exact native request and independently compare returned decisions against the original keys for each budget."))
    ordinary.AREA=ordinary_grade.AREA=identity.AREA=AREA
    identity.TRIAL=identity_grade.TRIAL=AREA/"identity-replay"
    if action=="original":
        ordinary.run("001")
        return ordinary_grade.verify("001")
    if action=="identity":
        identity.run("001")
        return identity_grade.verify("001")
    assert action=="verify"
    plan=read(checked(protocol))
    results={}
    for name,grader,folder in (("original",ordinary_grade,"original-replay"),("identity",identity_grade,"identity-replay")):
        reg=read(AREA/folder/"001/registration.json")
        assert reg["subject"]==subject and reg["candidate"]==plan["archive"]
        score=grader.verify("001")
        result=read(checked(score))
        previous=read(checked(plan[name]))
        comparison="statistics" if name=="identity" else "panels"
        assert result[comparison]==previous[comparison]
        results[name]=score
    return immutable(AREA/"history-review.json",dict(program=ref(HERE),registration=protocol,results=results,
        original_requests=288,historical_identity_requests=576,physical_model_calls=0,same_scores_as_parent=True))


if __name__=="__main__":
    print(verify(sys.argv[1] if len(sys.argv)>1 else "verify"))
