"""Seal a source-presentation revision from a pinned predecessor and one reviewed product member."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CHOICES, LOCK, ROOT, WS, now, paths, ref, save, write


def build(version,parent_pin,choice_pin):
    assert version.isdecimal() and len(version)==3 and int(version)>=31
    out,candidate=paths(version)
    _,parent=paths(f"{int(version)-1:03d}")
    assert ref(parent)["sha256"]==parent_pin and ref(ROOT/CHOICES)["sha256"]==choice_pin
    with ZipFile(parent) as archive:
        lock,workspace=archive.read(LOCK),archive.read(WS)
        manifest=json.loads(lock)
        assert manifest["added"][CHOICES]==sha256(archive.read(CHOICES)).hexdigest()!=choice_pin
    manifest["added"][CHOICES]=choice_pin
    updated=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    old=sha256(lock).hexdigest().encode()
    assert workspace.count(old)==1
    write(LOCK,lock,updated)
    write(WS,workspace,workspace.replace(old,sha256(updated).hexdigest().encode()))
    out.mkdir(parents=True,exist_ok=True)
    if not candidate.parent.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        from build import build as bundle
        with TemporaryDirectory(dir=out) as tmp:
            folder=Path(tmp)/"candidate"
            bundle(folder,parent,[CHOICES,LOCK,WS])
            folder.rename(candidate.parent)
    description=candidate.with_name("build.json")
    payload=json.loads(description.read_bytes())
    assert payload["previous"]==parent_pin and payload["candidate_sha256"]==ref(candidate)["sha256"]
    assert {r["path"]:r["after"] for r in payload["changed"]}=={f:ref(ROOT/f)["sha256"] for f in (CHOICES,LOCK,WS)}
    impact=out/"impact.json"
    item=dict(candidate=ref(candidate), parent=ref(parent),build=ref(description),builder=ref(Path(__file__).resolve()),
              product_member=CHOICES,product_sha256=choice_pin,scope="Bounded choice presentation with original source, option, provider and authorization contracts.")
    if impact.exists():
        saved=json.loads(impact.read_bytes())
        assert all(saved[k]==v for k,v in item.items())
    else:
        save(impact,dict(registered_at=now(),**item))
    print(ref(candidate))


if __name__=="__main__":
    build(*sys.argv[1:])
