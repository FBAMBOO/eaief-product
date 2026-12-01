"""Exercise both normal cold-install entry points of the separate 042 output candidate."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_claim_delivery_042 import AREA, ROOT, CHECK, CONTEXT, LOCK, WS
from verify_system_reuse import ref,read,checked
from verify_system_root_causes_025 import immutable
from system_choice_regression_025 import stamp

HERE=Path(__file__).resolve()
DEST=AREA/"installation"


def run():
    sys.path.insert(0,str(ROOT/"tests/reference_revision"));import launcher_shutdown as launcher
    class Paths:
        def __truediv__(self,name):
            return {"launcher-shutdown-regression":DEST,"reference-product-012":AREA/"candidate"}[name]
    launcher.RUN=Paths()
    plan=DEST/"registration.json"
    immutable(plan,dict(registered=read(plan)["registered"] if plan.exists() else stamp(),program=ref(HERE),
        subject=ref(AREA/"subject.json"),harness=ref(Path(launcher.__file__)),modes=["registered","isolated"]))
    for mode in ("registered","isolated"):
        group="042"
        n=1
        while (DEST/group/mode).exists() and not (DEST/group/mode/"complete.json").exists():
            n+=1;group="042-r"+str(n)
        if not (DEST/group/mode/"complete.json").exists():
            os.environ["EAIEF_LAUNCH_RESULT_GROUP"]=group
            launcher.run("042",mode)
    return verify()


def verify():
    reg=ref(DEST/"registration.json");plan=read(checked(reg));subj=read(checked(plan["subject"]))
    assert plan["program"]==ref(HERE)
    checked(plan["harness"])
    with ZipFile(checked(subj["candidate"])) as package:
        inventory=json.loads(package.read("inventory.json"))
        digest=sha256(package.read("inventory.json")).hexdigest()
        lock=json.loads(package.read(LOCK))
        assert inventory[CHECK]==lock["added"][CHECK] and inventory[CONTEXT]==lock["replacements"][CONTEXT]["development_sha256"]
        assert package.read(WS).count(inventory[LOCK].encode())==1
    modes={}
    for mode,view in (("registered","U01"),("isolated","U04")):
        [seal]=list(DEST.glob("042*/"+mode+"/complete.json"))
        batch=read(seal)
        assert (batch["release"],batch["mode"],batch["clean_install_removed"])==("042",mode,True)
        for name,pin in batch["results"].items():assert checked(pin)==seal.parent/name
        start=read(seal.parent/"installation.json");after=read(seal.parent/"after-close.json")
        assert start["candidate_sha256"]==subj["candidate"]["sha256"] and start["inventory_sha256"]==digest and start["validated_members"]==len(inventory)
        for n in ("browser.json","browser-attach.json"):
            b=read(seal.parent/n)
            assert b["host"]=="127.0.0.1" and b["view"]==view and dict(b["responses"])=={s:200 for s in
                ["/workspace/"+view,"/api/session","/api/views","/api/views/"+view]}
        assert all(after[k] for k in ("listener_closed","session_removed","private_workspace_removed",
                                      "pg_data_and_private_root_removed","all_service_processes_exited"))
        assert not after["remaining_browser_descendants"] and after["exit"]==after["tracebacks"]==after["stderr_bytes"]==0
        modes[mode]=ref(seal)
    return immutable(DEST/"independent-review.json",dict(program=plan["program"],subject=plan["subject"],
        registration=reg,archive=subj["candidate"],modes=modes,installed_members=len(inventory),cold_starts=2))


if __name__=="__main__":print(run() if sys.argv[1:]==["run"] else verify())
