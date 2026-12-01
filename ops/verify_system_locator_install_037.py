"""Independently validate archived 037 against its stable 035 parent and both real cold launches."""
import json
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import CHOICES, LOCK, WS, inventory
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify(version):
    assert version == "037"
    folder = OUT.parent / ("release-" + version)
    impact = read(folder / "impact.json")
    candidate = checked(impact["candidate"])
    parent = checked(impact["parent"])
    assert candidate == folder / "candidate/EAIEF-REF.zip"
    assert parent == OUT.parent / "release-035/candidate/EAIEF-REF.zip"
    assert impact["parent"]["sha256"] == "45688ce1ad9672a448157696d232335709adc358e992f4e423d841bdc570e9c1"
    build = read(checked(impact["build"]))
    checked(impact["builder"])
    assert build["previous"] == impact["parent"]["sha256"] and build["candidate_sha256"] == impact["candidate"]["sha256"]
    assert build["generator_sha256"] == ref(ROOT/"tests/reference_revision/f4/build.py")["sha256"]
    with ZipFile(parent) as old, ZipFile(candidate) as new:
        previous, current = inventory(old), inventory(new)
        assert previous.keys() == current.keys() and len(current) == build["files"]
        changed = {n for n in current if current[n] != previous[n]}
        assert changed == {CHOICES, LOCK, WS} and impact["product_sha256"] == current[CHOICES]
        assert sorted(build["changed"], key=lambda r: r["path"]) == [
            dict(path=n, before=previous[n], after=current[n]) for n in sorted(changed)]
        assert build["byte_identical"] == {n: h for n, h in current.items() if n not in changed}
        lock = json.loads(old.read(LOCK))
        assert lock["added"][CHOICES] == previous[CHOICES]
        lock["added"][CHOICES] = current[CHOICES]
        assert json.loads(new.read(LOCK)) == lock and old.read(WS).count(previous[LOCK].encode()) == 1
        assert old.read(WS).replace(previous[LOCK].encode(), current[LOCK].encode()) == new.read(WS)
        inv = sha256(new.read("inventory.json")).hexdigest()
    modes = {}
    for mode, view, setting in [("registered","U01","explicit relative paths"),("isolated","U04","product runtime defaults")]:
        root = folder / "installation" / "037-attempt-002" / mode
        end = read(root/"complete.json")
        assert (end["release"],end["mode"],end["clean_install_removed"]) == (version,mode,True)
        names = ["installation.json","browser.json","browser-attach.json","before-close.json","after-close.json"]
        assert set(names) == set(end["results"]) and all(checked(end["results"][n]) == root/n for n in names)
        install, first, second, before, after = [read(root/n) for n in names]
        assert install["candidate_sha256"] == impact["candidate"]["sha256"] and install["inventory_sha256"] == inv
        assert install["validated_members"] == len(current) and install["launcher_sha256"] == current["ops/open_workspace.py"]
        assert install["setting"] == setting and install["at"] < first["at"] < second["at"] < end["at"]
        for browser in (first,second):
            assert browser["host"] == "127.0.0.1" and browser["view"] == view and browser["port"] == before["loopback_port"]
            assert browser["browser"] and "EAIEF" in browser["title"]
            assert dict(browser["responses"]) == {r:200 for r in ["/workspace/"+view,"/api/session","/api/views","/api/views/"+view]}
        exits = read(root/"native-exits.json")
        assert set(exits) == {"powershell","supervisor","worker"} and all(p["exit"] == 0 for p in exits.values())
        parents = {p["pid"]:p["ppid"] for p in before["processes"]}
        assert before["parent"] == exits["powershell"]["pid"] == parents[exits["supervisor"]["pid"]]
        assert exits["supervisor"]["pid"] == parents[exits["worker"]["pid"]]
        assert after["native_postmasters"] > 0 and set(after["native_pids"]) == {p["pid"] for p in before["clusters"]}
        assert after["tracebacks"] == after["exit"] == after["stderr_bytes"] == 0 and not after["remaining_browser_descendants"]
        assert all(after[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
        modes[mode] = dict(start=install["at"], end=end["at"], view=view, receipt=ref(root/"complete.json"), exits=ref(root/"native-exits.json"))
    assert modes["registered"]["end"] < modes["isolated"]["start"]
    return immutable(OUT.parent/("remediation-"+version)/"review/installation.json", dict(version=version,
        program=ref(Path(__file__).resolve()), candidate=impact["candidate"], parent=impact["parent"],
        impact=ref(folder/"impact.json"), retry=ref(OUT.parent/"remediation-037/installation/retry-registration.json"), inventory_sha256=inv, members=len(current), changes=sorted(changed), modes=modes))


if __name__ == "__main__":
    print(verify(sys.argv[1]))
