"""Merge the audited subscriber component and the compatible source renderer into the 032 package."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CHOICES, LOCK, ROOT, WS, now, paths, ref, save, write

ADAPTER = "adapters/engineering/__init__.py"
FOLDER, CANDIDATE = paths("033")
_, PARENT = paths("032")
COMPONENT = FOLDER.parent/"remediation-031/subscriber-audit-component/candidate/EAIEF-REF.zip"


def build(choice_pin):
    assert ref(PARENT)["sha256"] == "abd0db84f061828e1e7f93787cdda1fde3cb3095d76e2a22c9b133c8a0527b4c"
    assert ref(COMPONENT)["sha256"] == "9fe5d332a8838ad227ac48263874969c44a5e1a0e424458eccf506a61e02c992"
    assert ref(ROOT/CHOICES)["sha256"] == choice_pin
    with ZipFile(PARENT) as old, ZipFile(COMPONENT) as component:
        assert (ROOT/ADAPTER).read_bytes() == component.read(ADAPTER)
        lock, launcher = old.read(LOCK), old.read(WS)
        data = json.loads(lock)
        assert data["added"][CHOICES] == sha256(old.read(CHOICES)).hexdigest() != choice_pin
        assert data["replacements"][ADAPTER]["development_sha256"] == sha256(old.read(ADAPTER)).hexdigest()
        data["added"][CHOICES] = choice_pin
        data["replacements"][ADAPTER]["development_sha256"] = ref(ROOT/ADAPTER)["sha256"]
    updated = (json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode()
    old_pin = sha256(lock).hexdigest().encode()
    assert launcher.count(old_pin) == 1
    write(LOCK,lock,updated)
    write(WS,launcher,launcher.replace(old_pin,sha256(updated).hexdigest().encode()))
    FOLDER.mkdir(parents=True,exist_ok=True)
    changes = [CHOICES,ADAPTER,LOCK,WS]
    if not CANDIDATE.parent.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        from build import build as bundle
        with TemporaryDirectory(dir=FOLDER) as tmp:
            folder = Path(tmp)/"candidate"
            bundle(folder,PARENT,changes)
            folder.rename(CANDIDATE.parent)
    record = CANDIDATE.with_name("build.json")
    result = json.loads(record.read_bytes())
    assert result["previous"] == ref(PARENT)["sha256"] and result["candidate_sha256"] == ref(CANDIDATE)["sha256"]
    assert {r["path"]:r["after"] for r in result["changed"]} == {p:ref(ROOT/p)["sha256"] for p in changes}
    impact = FOLDER/"impact.json"
    body = dict(parent=ref(PARENT),candidate=ref(CANDIDATE),component=ref(COMPONENT),product_sha256=choice_pin,
        build=ref(record),builder=ref(Path(__file__).resolve()),scope="Source rendering, lossless token-budget compatibility, and audited normal report subscription handling.")
    if impact.exists():
        assert json.loads(impact.read_bytes()) == dict(body,registered_at=json.loads(impact.read_bytes())["registered_at"])
    else:
        save(impact,dict(registered_at=now(),**body))
    print(ref(CANDIDATE))


if __name__=="__main__":
    build(sys.argv[1])
