"""Seal source-authorized native operations over the 029 installation."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import LOCK, ROOT, WS, now, paths, ref, save, write

PARENT = "421411190597f3362740314dfec363d2923e399c210ff903a2609c167c35d063"
MEMBERS = {
    "src/eaief/context/disposition.py": "06b6f40acd6847c158d0b935b8b811ab8f434968904134f69737353ede415464",
    "src/eaief/context/__init__.py": "bb76ae91ae834b863eeaef0231426185bf44b370c4b456189bc6c13b8ed5addf",
    "adapters/engineering/__init__.py": "09dc09c25254335a6a3475b6bf76359687f686e37350031917328255d6184fff"
}


def build():
    _, parent = paths("029")
    out, candidate = paths("030")
    assert ref(parent)["sha256"] == PARENT
    with ZipFile(parent) as archive:
        lock, workspace = archive.read(LOCK), archive.read(WS)
        manifest = json.loads(lock)
        for name, expected in MEMBERS.items():
            assert ref(ROOT/name)["sha256"] == expected
            if name in manifest["replacements"]:
                entry = manifest["replacements"][name]
                assert entry["development_sha256"] == sha256(archive.read(name)).hexdigest()
                entry["development_sha256"] = expected
            else:
                assert name not in archive.namelist() and name not in manifest["added"]
                manifest["added"][name] = expected
    changed = (json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    previous_pin = sha256(lock).hexdigest().encode()
    assert workspace.count(previous_pin) == 1
    write(LOCK,lock,changed)
    write(WS,workspace,workspace.replace(previous_pin,sha256(changed).hexdigest().encode()))
    members = [*MEMBERS,LOCK,WS]
    out.mkdir(parents=True,exist_ok=True)
    if not candidate.parent.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        from build import build as bundle
        with TemporaryDirectory(prefix="staging-",dir=out) as tmp:
            staged = Path(tmp)/"candidate"
            bundle(staged,parent,members)
            staged.rename(candidate.parent)
    description = candidate.with_name("build.json")
    inventory = json.loads(description.read_bytes())
    assert inventory["previous"] == PARENT and inventory["candidate_sha256"] == ref(candidate)["sha256"]
    assert {row["path"]:row["after"] for row in inventory["changed"]} == {name:ref(ROOT/name)["sha256"] for name in members}
    impact = out/"impact.json"
    record = dict(candidate=ref(candidate), parent=ref(parent), build=ref(description), builder=ref(Path(__file__).resolve()),
                  scope="Explicit source-authorized native metadata, relation and report dispositions. Each action requires its native port and current source authorization.")
    if impact.exists():
        existing = json.loads(impact.read_bytes())
        assert all(existing[k]==v for k,v in record.items())
    else:
        save(impact,dict(registered_at=now(),**record))
    print(ref(candidate))


if __name__ == "__main__":
    build()
