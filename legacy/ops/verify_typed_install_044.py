"""Verify both normal cold entry points of the typed-format distribution."""
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_typed_claims_044 import AREA
from system_choice_regression_025 import stamp
from verify_system_reuse import ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable

DEST=AREA/"installation"
VIEWS={"registered":"U01","isolated":"U04"}


def review(run=False):
    sys.path.insert(0,str(ROOT/"tests/reference_revision"))
    import launcher_shutdown as launcher
    subject=ref(AREA/"subject.json")
    archive=read(checked(subject))["candidate"]
    reg=DEST/"registration.json"
    registration=immutable(reg,dict(registered=read(reg)["registered"] if reg.exists() else stamp(),
        program=ref(Path(__file__).resolve()),subject=subject,archive=archive,harness=ref(Path(launcher.__file__)),views=VIEWS))
    class Locations:
        def __truediv__(self,name):
            return {"launcher-shutdown-regression":DEST,"reference-product-012":AREA/"candidate"}[name]
    launcher.RUN=Locations()
    receipts={}
    for mode,view in VIEWS.items():
        complete=list(DEST.glob("044*/"+mode+"/complete.json"))
        if not complete and run:
            group="044"; attempt=1
            while (DEST/group/mode).exists():
                attempt+=1
                group="044-r"+str(attempt)
            os.environ["EAIEF_LAUNCH_RESULT_GROUP"]=group
            launcher.run("044",mode)
            complete=[DEST/group/mode/"complete.json"]
        end,=complete
        receipt=read(end)
        assert receipt["release"]=="044" and receipt["mode"]==mode and receipt["clean_install_removed"]
        assert all(checked(v)==end.parent/k for k,v in receipt["results"].items())
        assert read(end.parent/"installation.json")["candidate_sha256"]==archive["sha256"]
        for observation in ("browser.json","browser-attach.json"):
            response=read(end.parent/observation)
            assert response["host"]=="127.0.0.1" and response["view"]==view
            assert dict(response["responses"])==dict.fromkeys(["/workspace/"+view,"/api/session","/api/views","/api/views/"+view],200)
        closed=read(end.parent/"after-close.json")
        assert all(closed[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
        assert not closed["remaining_browser_descendants"] and closed["exit"]==closed["tracebacks"]==closed["stderr_bytes"]==0
        receipts[mode]=ref(end)
    return immutable(DEST/"independent-review.json",dict(program=ref(Path(__file__).resolve()),
        registration=registration,archive=archive,modes=receipts))


if __name__=="__main__":
    print(review(sys.argv[1:]==["run"]))
