"""Bind the development merge to the tested package and resolve the prior protected source revision."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_claim_lifecycle_043 import AREA, CHECK, PARENT
from verify_system_reuse import ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable

MERGE="89b57c7711ef7f977b356f73ae2333046c252658"


def verify():
    before=ref(PARENT/"subject.json")
    after=ref(AREA/"subject.json")
    old,new=read(checked(before)),read(checked(after))
    merged=subprocess.check_output(["git","rev-list","--parents","-1",MERGE],cwd=ROOT,text=True).split()
    assert len(merged)==3 and merged[2]==new["commit"]
    target=subprocess.check_output(["git","show",MERGE+":"+CHECK],cwd=ROOT)
    tests=subprocess.check_output(["git","show",MERGE+":"+new["test_file"]],cwd=ROOT)
    assert sha256(tests).hexdigest()==new["test_sha256"]
    historic=ref(PARENT/"independent-delivery-review/after-r3"/CHECK)
    assert historic["sha256"]==old["product"][CHECK]["sha256"]
    with ZipFile(checked(old["candidate"])) as a, ZipFile(checked(new["candidate"])) as b:
        assert a.read(CHECK)==checked(historic).read_bytes()
        assert b.read(CHECK)==target and sha256(target).hexdigest()==new["member_sha256"]
    evidence=[ref(AREA/p) for p in ("independent/review.json","history-review.json","installation/independent-review.json")]
    assert read(checked(evidence[0]))["passed"]["043"]==12
    assert read(checked(evidence[1]))["same_scores_as_parent"]
    assert set(read(checked(evidence[2]))["modes"])=={"registered","isolated"}
    return immutable(AREA/"development-merge.json",dict(program=ref(Path(__file__).resolve()),merge=MERGE,
        prior=before,subject=after,member=CHECK,integrated_sha256=sha256(target).hexdigest(),test_sha256=new["test_sha256"],
        historical_source=dict(recorded=old["product"][CHECK],as_executed=historic),checks=evidence,
        scope="Internal development integration. Each prospective native trial and formal stage retains its own registered subject and qualification."))


if __name__=="__main__":
    print(verify())
