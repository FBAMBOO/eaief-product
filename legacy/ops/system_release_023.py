"""Seal the context policy conflict disposition update without altering release 022 history."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_018 import write
from system_release_020 import LOCK,WS
from system_release_022 import CTX,POLICY
from system_release_impact import inventory
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
OLD,PREV=paths("022");OUT,PKG=paths("023")

def build():
    pin=lambda b:sha256(b).hexdigest()
    assert ref(PREV)["sha256"]=="04a279f6e02eddac2b71cc8f4790e412540475dd473a1dfa94fd3c404954c5e7"
    assert ref(ROOT/CTX)["sha256"]=="08dc8fdaa2c64e5ba36c7bdd7780d841d2407fc5eba8cb4c7adb67e59d848ffd"
    assert ref(ROOT/POLICY)["sha256"]=="5da7bdcf45e23e6b3f810061ae776d2c5023c2aee9f57ce58fac6f21669d6502"
    pred=BASE/"evaluation/policy-product-022/run-001/end.json";plan=BASE/"evaluation/policy-resolution-023/integration-contract.json"
    assert pred.is_file() and plan.is_file()
    with ZipFile(PREV) as z:
        old_lock=z.read(LOCK);old_ws=z.read(WS);manifest=json.loads(old_lock)
        assert manifest["replacements"][CTX]["development_sha256"]==pin(z.read(CTX))
        assert manifest["added"][POLICY]==pin(z.read(POLICY))
    manifest["replacements"][CTX]["development_sha256"]=ref(ROOT/CTX)["sha256"]
    manifest["added"][POLICY]=ref(ROOT/POLICY)["sha256"]
    new_lock=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    assert old_ws.count(pin(old_lock).encode())==1
    write(LOCK,old_lock,new_lock);write(WS,old_ws,old_ws.replace(pin(old_lock).encode(),pin(new_lock).encode()))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));from build import build as bundle
    bundle(PKG.parent,PREV,[CTX,POLICY,LOCK,WS])
    old,new=inventory(PREV),inventory(PKG)
    for path,table in ((PREV,old),(PKG,new)):
        with ZipFile(path) as z:table["inventory.json"]=pin(z.read("inventory.json"))
    rows=[dict(path=k,before=old.get(k),after=new.get(k),status="equal" if new.get(k)==old.get(k) else "changed") for k in sorted(old.keys()|new.keys())]
    changed=[r["path"] for r in rows if r["status"]!="equal"];assert set(changed)=={CTX,POLICY,LOCK,WS,"inventory.json"}
    save(OUT/"impact.json",dict(registered_at=now(),candidate=ref(PKG),parent=ref(PREV),build=ref(PKG.with_name("build.json")),changed=changed,members=rows,
        deficit=ref(pred),registered_criteria=ref(plan),scope="Typed policies for a shared source identity/revision; serialization, current-scope reopen, inherited source digests and supervised output checks must be measured on this candidate. Other distinct source identities or unparameterized decision intents remain independently assessable."))
if __name__=="__main__":build()

