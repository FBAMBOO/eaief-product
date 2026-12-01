"""Seal the recursive derivation fix on 019 and retain the original reviewed component family."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_trace_release import paths
from system_source_acceptance import ROOT,ref,read,save,now
from system_release_impact import inventory
from system_release_018 import write

OLD,SOURCE=paths("019");OUT,PKG=paths("020")
REL="src/eaief/relations/__init__.py"
LOCK="integrations/20261130/context-inspector/development-components.json"
WS="integrations/20261130/context-inspector/workspace.py"


def build():
    pin=lambda b:sha256(b).hexdigest()
    assert ref(SOURCE)["sha256"]=="484befbc6ed114ea19c80baf96ae043d560170e09f57945fc9b5f9e0fd71c0ae"
    assert ref(ROOT/REL)["sha256"]=="d85719b9036358c37f36ee9cac4713505a94ecbf0fbaf904925a614f9bf65063"
    with ZipFile(SOURCE) as z:
        old_lock=z.read(LOCK);old_ws=z.read(WS);old_source=z.read(REL);manifest=json.loads(old_lock)
        entry=manifest["replacements"][REL]
        assert entry["development_sha256"]==pin(old_source)=="288ef2e5ba72ae32b5a6866fa7ca9c159931a818bae7cf1903d029f00b82a118"
        assert entry["reviewed_sha256"]==pin(z.read("src/eaief/relations/reviewed_relations.py"))
    entry["development_sha256"]=ref(ROOT/REL)["sha256"]
    new_lock=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    assert old_ws.count(pin(old_lock).encode())==1
    write(LOCK,old_lock,new_lock)
    write(WS,old_ws,old_ws.replace(pin(old_lock).encode(),pin(new_lock).encode()))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));from build import build as bundle
    bundle(PKG.parent,SOURCE,[REL,LOCK,WS])
    old,new=inventory(SOURCE),inventory(PKG)
    for path,rows in ((SOURCE,old),(PKG,new)):
        with ZipFile(path) as z:rows["inventory.json"]=pin(z.read("inventory.json"))
    changes=[k for k in sorted(old.keys()|new.keys()) if old.get(k)!=new.get(k)]
    assert changes==sorted((REL,LOCK,WS,"inventory.json"))
    save(OUT/"impact.json",dict(registered_at=now(),candidate=ref(PKG),parent=ref(SOURCE),build=ref(OUT/"candidate/build.json"),
        changed=changes,members=[dict(path=k,before=old.get(k),after=new.get(k),status="equal" if old.get(k)==new.get(k) else "changed") for k in sorted(old.keys()|new.keys())],
        retained_reviewed=entry["reviewed_sha256"],scope="Relation roots, conflicts and witnesses must be re-evaluated for recipes consuming authority-derived roots. Existing M15 score remedy, native deploy and other unrelated paths retain candidate-specific provenance; compare original dependency closure."))


if __name__=="__main__":build()

