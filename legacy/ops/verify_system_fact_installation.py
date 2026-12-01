"""Verify the source-fact delivery builds against their installed files and live launcher observations."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, checked, read, ref
from verify_system_root_causes_025 import BASE, immutable


def verify(version):
    assert version in ("027","028")
    folder = BASE.parent / ("release-" + version)
    build = read(folder/"impact.json")
    spec = read(checked(build["build"]))
    pkg, parent = checked(build["candidate"]), checked(build["parent"])
    assert spec["previous"]==build["parent"]["sha256"] and spec["candidate_sha256"]==build["candidate"]["sha256"]
    with ZipFile(pkg) as z, ZipFile(parent) as previous:
        inventory = json.loads(z.read("inventory.json"))
        assert z.testzip() is None and set(z.namelist())==set(inventory)|{"inventory.json"}
        changes = {row["path"]:row for row in spec["changed"]}
        for f,h in inventory.items():
            assert sha256(z.read(f)).hexdigest()==h
            if f in changes:
                assert changes[f]["after"]==h
                if changes[f]["before"]:
                    assert sha256(previous.read(f)).hexdigest()==changes[f]["before"]
            else:
                assert z.read(f)==previous.read(f)
        assert set(previous.namelist()) <= set(z.namelist())
    modes = {}
    for name in ("registered","isolated"):
        path = folder/"installation"/version/name
        end = read(path/"complete.json")
        for link in end["results"].values():
            checked(link)
        setup, close = read(path/"installation.json"),read(path/"after-close.json")
        assert end["mode"]==name and end["release"]==version and end["clean_install_removed"]
        assert setup["candidate_sha256"]==build["candidate"]["sha256"] and setup["validated_members"]==len(inventory)
        assert close["exit"]==0 and not close["tracebacks"] and not close["remaining_browser_descendants"]
        assert all(close[k] for k in ("session_removed","private_workspace_removed","listener_closed","all_service_processes_exited","pg_data_and_private_root_removed"))
        exits = read(path/"native-exits.json")
        assert all(r["exit"]==0 for r in exits.values())
        modes[name]=dict(started=setup["at"],ended=end["at"],end=ref(path/"complete.json"),processes=ref(path/"native-exits.json"))
    return immutable(BASE.parent/("remediation-"+version)/"review/installation.json",
        dict(program=ref(Path(__file__).resolve()),version=version,candidate=build["candidate"],parent=build["parent"],
             build=build["build"],registered_files=len(inventory),paths=sorted(changes),modes=modes))


if __name__=="__main__":
    print(verify(sys.argv[1]))
