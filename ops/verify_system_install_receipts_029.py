"""Recompute the 028→029 distribution delta and both 029 native launcher lifecycles."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

PARENT = "0cfca4ff298bc61b41a02fd0db66a968ee4b9757f4c76a7e7e0e3b278e7bcdb5"
CANDIDATE = "421411190597f3362740314dfec363d2923e399c210ff903a2609c167c35d063"
CTX = "src/eaief/context/__init__.py"
CHOICES = "src/eaief/context/choices.py"
LOCK = "integrations/20261130/context-inspector/development-components.json"
WS = "integrations/20261130/context-inspector/workspace.py"


def inventory(archive):
    files = archive.namelist()
    manifest = json.loads(archive.read("inventory.json"))
    assert len(files) == len(set(files)) and set(files) == set(manifest) | {"inventory.json"}
    assert archive.testzip() is None
    assert {f: sha256(archive.read(f)).hexdigest() for f in manifest} == manifest
    return manifest


def lifecycle(folder, mode, manifest, inventory_sha):
    f = folder / "installation" / "029" / mode
    end = read(f / "complete.json")
    assert end["clean_install_removed"] and (end["release"], end["mode"]) == ("029", mode)
    names = ("installation.json", "browser.json", "browser-attach.json", "before-close.json", "after-close.json")
    assert set(end["results"]) == set(names)
    assert all(checked(end["results"][n]) == f/n for n in names)
    install, first, attach, before, after = [read(f/n) for n in names]
    assert install["candidate_sha256"] == CANDIDATE and install["validated_members"] == len(manifest)
    assert install["inventory_sha256"] == inventory_sha and install["launcher_sha256"] == manifest["ops/open_workspace.py"]
    assert install["setting"] == {"registered":"explicit relative paths", "isolated":"product runtime defaults"}[mode]
    assert install["at"] < first["at"] < attach["at"] < end["at"]
    view = {"registered":"U01", "isolated":"U04"}[mode]
    for window in [first, attach]:
        assert (window["host"], window["port"], window["view"]) == ("127.0.0.1", before["loopback_port"], view)
        assert window["browser"] and "EAIEF" in window["title"]
        assert dict(window["responses"]) == {route:200 for route in ("/workspace/"+view, "/api/session", "/api/views", "/api/views/"+view)}
    exits = read(f / "native-exits.json")
    assert set(exits) == {"powershell", "supervisor", "worker"} and all(item["exit"] == 0 for item in exits.values())
    chain = {row["pid"]:row["ppid"] for row in before["processes"]}
    assert before["parent"] == exits["powershell"]["pid"] == chain[exits["supervisor"]["pid"]]
    assert chain[exits["worker"]["pid"]] == exits["supervisor"]["pid"]
    assert after["exit"] == after["tracebacks"] == 0 and not after["remaining_browser_descendants"]
    assert all(after[name] for name in ("listener_closed","session_removed","private_workspace_removed",
                                        "pg_data_and_private_root_removed","all_service_processes_exited"))
    pids = {c["pid"] for c in before["clusters"]}
    assert len(pids) == after["native_postmasters"] > 0 and pids == set(after["native_pids"])
    return dict(start=install["at"], end=end["at"], setting=install["setting"], loopback_port=before["loopback_port"],
                browser=first["browser"], page=first["title"], clusters=len(pids), complete=ref(f/"complete.json"),
                native_exits=ref(f/"native-exits.json"), evidence=end["results"])


def verify():
    folder = OUT.parent / "release-029"
    impact_file = folder / "impact.json"
    impact = read(impact_file)
    assert (impact["parent"]["sha256"], impact["candidate"]["sha256"]) == (PARENT, CANDIDATE)
    build = read(checked(impact["build"]))
    checked(impact["builder"])
    assert build["previous"] == PARENT and build["candidate_sha256"] == CANDIDATE
    assert build["generator_sha256"] == ref(ROOT / "tests/reference_revision/f4/build.py")["sha256"]
    with ZipFile(checked(impact["parent"])) as old, ZipFile(checked(impact["candidate"])) as new:
        previous, current = inventory(old), inventory(new)
        assert previous.keys() == current.keys() and build["files"] == len(current)
        delta = [dict(path=n,before=previous[n],after=current[n]) for n in sorted(current) if previous[n] != current[n]]
        assert sorted(build["changed"], key=lambda d:d["path"]) == delta and {d["path"] for d in delta} == {CTX, CHOICES, LOCK, WS}
        assert build["byte_identical"] == {n:h for n,h in current.items() if previous[n] == h}
        lock = json.loads(old.read(LOCK))
        assert lock["replacements"][CTX]["development_sha256"] == previous[CTX] and lock["added"][CHOICES] == previous[CHOICES]
        lock["replacements"][CTX]["development_sha256"] = current[CTX]
        lock["added"][CHOICES] = current[CHOICES]
        assert lock == json.loads(new.read(LOCK))
        assert old.read(WS).count(previous[LOCK].encode()) == 1
        assert old.read(WS).replace(previous[LOCK].encode(), current[LOCK].encode()) == new.read(WS)
        checksum = sha256(new.read("inventory.json")).hexdigest()
    modes = {m:lifecycle(folder, m, current, checksum) for m in ("registered","isolated")}
    assert modes["registered"]["end"] < modes["isolated"]["start"]
    return immutable(OUT.parent/"remediation-029/review/installation.json", dict(program=ref(Path(__file__).resolve()),
        impact=ref(impact_file), build=impact["build"], parent=impact["parent"], candidate=impact["candidate"],
        payload_members=len(current), unchanged_payload=len(build["byte_identical"]), changed_payload=delta,
        generated_index_sha256=checksum, normal_installations=modes,
        scope="Two local cold installations, UI startup and attach, native processes and clean shutdown."))


if __name__ == "__main__":
    print(verify())
