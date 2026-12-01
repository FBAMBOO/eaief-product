"""Run and verify the registered and isolated cold lifecycles on the 036 release."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import ROOT,paths,ref,now
from verify_system_reuse import checked,read
from verify_system_root_causes_025 import immutable

REL,ZIP=paths("036")
AREA=REL.parent/"remediation-036/installation"
SELF=Path(__file__).resolve()


def run():
    sys.path.insert(0,str(ROOT/"tests/reference_revision"));import launcher_shutdown as launcher
    class RunPaths:
        def __truediv__(self,name):return {"launcher-shutdown-regression":REL/"installation","reference-product-012":ZIP.parent}[name]
    launcher.RUN=RunPaths()
    impact=read(REL/"impact.json");archive=ref(ZIP);assert impact["candidate"]==archive
    reg=AREA/"registration.json";immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else now(),candidate=archive,
        impact=ref(REL/"impact.json"),method=ref(Path(launcher.__file__)),program=ref(SELF),modes=["registered","isolated"],
        scope="Install from the literal formal distribution into a fresh private tree per mode. Verify actual browser launch and attach, four HTTP endpoints, archive inventory, process exits and all shutdown cleanup."))
    with ZipFile(ZIP) as z:index=sha256(z.read("inventory.json")).hexdigest();inventory=json.loads(z.read("inventory.json"))
    result={}
    for mode,view,setting in (("registered","U01","explicit relative paths"),("isolated","U04","product runtime defaults")):
        group="036";base=REL/"installation"/group/mode
        attempt=1
        while base.exists() and not (base/"complete.json").exists():
            attempt+=1;group=f"036-retry-{attempt:03}";base=REL/"installation"/group/mode
        if not (base/"complete.json").exists():
            os.environ["EAIEF_LAUNCH_RESULT_GROUP"]=group
            launcher.run("036",mode)
        seal=ref(base/"complete.json");end=read(checked(seal))
        assert (end["release"],end["mode"],end["clean_install_removed"])==("036",mode,True)
        for name,pin in end["results"].items():assert checked(pin)==base/name
        start=read(base/"installation.json");first=read(base/"browser.json");second=read(base/"browser-attach.json")
        active=read(base/"before-close.json");after=read(base/"after-close.json");exits=read(base/"native-exits.json")
        assert start["candidate_sha256"]==archive["sha256"] and start["inventory_sha256"]==index and start["validated_members"]==len(inventory)
        assert start["setting"]==setting and start["launcher_sha256"]==inventory["ops/open_workspace.py"]
        for actual in (first,second):
            assert actual["view"]==view and actual["host"]=="127.0.0.1" and actual["port"]==active["loopback_port"]
            assert actual["browser"] and "EAIEF" in actual["title"] and dict(actual["responses"])=={route:200 for route in (
                "/workspace/"+view,"/api/session","/api/views","/api/views/"+view)}
        assert set(exits)=={"powershell","supervisor","worker"} and all(e["exit"]==0 for e in exits.values())
        parent={e["pid"]:e["ppid"] for e in active["processes"]}
        assert active["parent"]==exits["powershell"]["pid"]==parent[exits["supervisor"]["pid"]]
        assert exits["supervisor"]["pid"]==parent[exits["worker"]["pid"]]
        assert {c["pid"] for c in active["clusters"]}==set(after["native_pids"]) and after["native_postmasters"]==len(set(after["native_pids"]))>0
        assert after["exit"]==after["stderr_bytes"]==after["tracebacks"]==0 and not after["remaining_browser_descendants"]
        assert all(after[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
        result[mode]=dict(status="PASS",group=group,complete=seal,exits=ref(base/"native-exits.json"),view=view,
                          started=start["at"],ended=end["at"],installed_members=len(inventory))
    return immutable(AREA/"independent-review.json",dict(registration=ref(reg),candidate=archive,modes=result,passed=len(result)==2))


if __name__=="__main__":print(run())
