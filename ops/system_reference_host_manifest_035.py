"""Register the installed reference host as a replacement and retain its reviewed predecessor."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_release_025 import LOCK, ROOT, WS, paths, ref
from verify_system_reuse import read
from verify_system_root_causes_025 import immutable

HOST = "tests/context/native_model.py"
BACKUP = str(Path(LOCK).parent.as_posix() + "/reviewed_native_model.py")
FOLDER, ZIP = paths("035")
PARENT_DIR, PARENT = paths("034")
_, REVIEWED = paths("033")


def build():
    failure = PARENT_DIR / "installation/034/isolated/stderr.log"
    assert "Workspace component changed: native_model.py" in failure.read_text(encoding="utf-8")
    assert ref(PARENT)["sha256"] == "80d45c91d9a2bb405f15e2971cefe23583ab7f3aab754ae7b441edff60e72397"
    with ZipFile(PARENT) as parent, ZipFile(REVIEWED) as prior:
        active = parent.read(HOST)
        old = prior.read(HOST)
        active_pin, old_pin = (sha256(x).hexdigest() for x in (active, old))
        revisions = json.loads(parent.read(LOCK))
        baseline = json.loads(parent.read("integrations/20261126/W12-T08-context-v2/build.json"))
        assert baseline["base_components"][HOST] == old_pin != active_pin
        assert HOST not in revisions["replacements"] and HOST not in revisions["added"] and BACKUP not in parent.namelist()
        revisions["replacements"][HOST] = dict(reviewed_file=Path(BACKUP).name, reviewed_sha256=old_pin, development_sha256=active_pin)
        updated = (json.dumps(revisions, ensure_ascii=False, indent=2) + "\n").encode()
        previous_pin = sha256(parent.read(LOCK)).hexdigest().encode()
        workspace = parent.read(WS)
        assert workspace.count(previous_pin) == 1
        payloads = {BACKUP: old, LOCK: updated, WS: workspace.replace(previous_pin, sha256(updated).hexdigest().encode())}
    FOLDER.mkdir(parents=True, exist_ok=True)
    if not ZIP.exists():
        sys.path.insert(0, str(ROOT / "tests/reference_revision/f4"))
        import build as pack
        with TemporaryDirectory(dir=FOLDER) as temp:
            base = Path(temp)
            for name, data in payloads.items():
                dest = base / "tree" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            pack.ROOT = base / "tree"
            pack.build(base / "candidate", PARENT, list(payloads))
            (base / "candidate").rename(ZIP.parent)
    built = ZIP.with_name("build.json")
    assert {r["path"]:r["after"] for r in read(built)["changed"]} == {k:sha256(v).hexdigest() for k,v in payloads.items()}
    return immutable(FOLDER / "impact.json", dict(builder=ref(Path(__file__).resolve()), build=ref(built), candidate=ref(ZIP),
        parent=ref(PARENT), historical_host_package=ref(REVIEWED), installation_failure=ref(failure),
        scope="Installed reference host pin and retained reviewed predecessor for cold launches. No changes to model, source, choice rendering, native host or scoring."))


if __name__ == "__main__":
    print(build())
