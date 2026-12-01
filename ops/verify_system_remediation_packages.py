"""Check both remediation distributions against their parent inventory and two actual launcher lifecycles."""
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_root_causes_025 import BASE, REVIEW, immutable
from verify_system_reuse import checked, read, ref


def verify():
    candidates = {}
    for n, module in [("025","choices"),("026","rate_comparison")]:
        folder = BASE.parent / ("release-" + n)
        impact = read(folder / "impact.json")
        pkg, parent = checked(impact["candidate"]), checked(impact["parent"])
        build = read(checked(impact["build"]))
        changed = {d["path"] for d in build["changed"]}
        assert changed == {"src/eaief/context/"+module+".py","src/eaief/context/__init__.py",
                           "integrations/20261130/context-inspector/development-components.json","integrations/20261130/context-inspector/workspace.py"}
        with ZipFile(pkg) as z, ZipFile(parent) as old:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
            assert set(z.namelist()) - set(old.namelist()) == {"src/eaief/context/"+module+".py"}
            assert not set(old.namelist()) - set(z.namelist())
            import json
            inv = json.loads(z.read("inventory.json"))
            assert set(z.namelist()) == set(inv) | {"inventory.json"}
            for name, digest in inv.items():
                body = z.read(name)
                assert sha256(body).hexdigest() == digest
                if name not in changed:
                    assert old.read(name) == body
            manifest = z.read("integrations/20261130/context-inspector/development-components.json")
            assert sha256(manifest).hexdigest().encode() in z.read("integrations/20261130/context-inspector/workspace.py")
            parts = json.loads(manifest)
            assert parts["added"]["src/eaief/context/"+module+".py"] == inv["src/eaief/context/"+module+".py"]
        windows = {}
        for mode in ("registered","isolated"):
            f = folder / "installation" / n / mode
            end = read(f / "complete.json")
            assert end["clean_install_removed"] and end["mode"] == mode and end["release"] == n
            for link in end["results"].values():
                checked(link)
            install, after, exits = (read(f / s) for s in ["installation.json","after-close.json","native-exits.json"])
            assert install["candidate_sha256"] == impact["candidate"]["sha256"] and install["at"] < end["at"]
            assert after["exit"] == 0 and all(after[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
            assert not after["remaining_browser_descendants"] and not after["tracebacks"] and all(v["exit"] == 0 for v in exits.values())
            windows[mode] = dict(start=install["at"],end=end["at"],receipt=ref(f/"complete.json"),exits=ref(f/"native-exits.json"))
        candidates[n] = dict(package=impact["candidate"],parent=impact["parent"],build=impact["build"],members=len(inv)+1,
                              delta=sorted(changed),normal_installations=windows)
    return immutable(REVIEW / "remediation-installations.json", dict(program=ref(Path(__file__).resolve()), candidates=candidates,
        scope="Normal cold launches, UI attachment, component pins and clean shutdown in two modes per package. Quality acceptance uses separate evidence."))


if __name__=="__main__":
    print(verify())
