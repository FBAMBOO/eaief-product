"""Check the package delta, component locks, two cold launches and native shutdown receipts for 030."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import CANDIDATE as PARENT, LOCK, WS, inventory
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable

CANDIDATE="23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
MEMBERS={LOCK,WS,"src/eaief/context/disposition.py","src/eaief/context/__init__.py","adapters/engineering/__init__.py"}


def installation(f, mode, candidate, members, inventory_pin):
    end=read(f/"complete.json")
    assert (end["release"],end["mode"],end["clean_install_removed"])==("030",mode,True)
    names=["installation.json","browser.json","browser-attach.json","before-close.json","after-close.json"]
    assert set(end["results"])==set(names) and all(checked(end["results"][n])==f/n for n in names)
    installed,opened,reattached,before,after=[read(f/n) for n in names]
    view=("U01" if mode=="registered" else "U04")
    assert installed["candidate_sha256"]==candidate and installed["validated_members"]==len(members)
    assert installed["setting"]==("explicit relative paths" if mode=="registered" else "product runtime defaults")
    assert installed["inventory_sha256"]==inventory_pin and installed["launcher_sha256"]==members["ops/open_workspace.py"]
    assert installed["at"] < opened["at"] < reattached["at"] < end["at"]
    for obs in (opened,reattached):
        assert (obs["view"],obs["host"],obs["port"])==(view,"127.0.0.1",before["loopback_port"])
        assert "EAIEF" in obs["title"] and obs["browser"]
        assert dict(obs["responses"])=={k:200 for k in ["/workspace/"+view,"/api/session","/api/views","/api/views/"+view]}
    native=read(f/"native-exits.json"); parents={p["pid"]:p["ppid"] for p in before["processes"]}
    assert set(native)=={"powershell","supervisor","worker"} and all(p["exit"]==0 for p in native.values())
    assert before["parent"]==native["powershell"]["pid"]==parents[native["supervisor"]["pid"]]
    assert parents[native["worker"]["pid"]]==native["supervisor"]["pid"]
    assert set(after["native_pids"])=={p["pid"] for p in before["clusters"]} and after["native_postmasters"]>0
    assert after["exit"]==after["tracebacks"]==after["stderr_bytes"]==0 and not after["remaining_browser_descendants"]
    assert all(after[k] for k in ["listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"])
    return dict(start=installed["at"],end=end["at"],view=view,setting=installed["setting"],loopback_port=before["loopback_port"],
        native_postmasters=after["native_postmasters"],receipt=ref(f/"complete.json"),native_exits=ref(f/"native-exits.json"))


def verify():
    candidate,paths=CANDIDATE,MEMBERS
    folder = OUT.parent/"release-030"; impact=read(folder/"impact.json")
    assert len(candidate)==64 and impact["candidate"]["sha256"]==candidate and impact["parent"]["sha256"]==PARENT
    build=read(checked(impact["build"]));checked(impact["builder"])
    assert build["previous"]==PARENT and build["candidate_sha256"]==candidate
    assert build["generator_sha256"]==ref(ROOT/"tests/reference_revision/f4/build.py")["sha256"]
    with ZipFile(checked(impact["parent"])) as old,ZipFile(checked(impact["candidate"])) as new:
        original,members=inventory(old),inventory(new)
        assert set(original)<=set(members) and len(members)==build["files"]
        delta=[dict(path=n,before=original.get(n),after=h) for n,h in sorted(members.items()) if original.get(n)!=h]
        assert delta==sorted(build["changed"],key=lambda r:r["path"]) and {r["path"] for r in delta}==set(paths)
        assert build["byte_identical"]=={n:h for n,h in members.items() if original.get(n)==h}
        old_lock=json.loads(old.read(LOCK));lock=json.loads(new.read(LOCK))
        expected=json.loads(old.read(LOCK))
        for member in set(paths)-{LOCK,WS}:
            if member in old_lock["replacements"]:
                assert old_lock["replacements"][member]["development_sha256"]==original[member]
                expected["replacements"][member]["development_sha256"]=members[member]
            else:
                assert old_lock["added"].get(member)==original.get(member)
                expected["added"][member]=members[member]
        assert lock==expected
        assert old.read(WS).count(original[LOCK].encode())==1
        assert old.read(WS).replace(original[LOCK].encode(),members[LOCK].encode())==new.read(WS)
        inventory_pin=sha256(new.read("inventory.json")).hexdigest()
    modes={m:installation(folder/"installation/030"/m,m,candidate,members,inventory_pin) for m in ("registered","isolated")}
    assert modes["registered"]["end"]<modes["isolated"]["start"]
    return immutable(OUT.parent/"remediation-030/review/installation.json",dict(program=ref(Path(__file__).resolve()),
        candidate=impact["candidate"],parent=impact["parent"],build=impact["build"],impact=ref(folder/"impact.json"),payloads=len(members),
        added=sorted(set(members)-set(original)),changed=delta,identical=len(build["byte_identical"]),inventory_sha256=inventory_pin,
        normal_installations=modes,scope="Cold install, browser launch/reattachment and native shutdown of the explicitly pinned 030 research candidate in two modes."))


if __name__=="__main__":
    print(verify())
