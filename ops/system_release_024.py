"""Seal domain-bound policy resolution and the reviewed provider's native SQLite lifetime fix."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_018 import write
from system_release_020 import LOCK,WS
from system_release_022 import CTX,POLICY,ROUTER
from system_release_impact import inventory
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
OLD,PREV=paths("023");OUT,PKG=paths("024")
def changed():
    pin=lambda b:sha256(b).hexdigest()
    assert ref(PREV)["sha256"]=="04c29ded8748dfaf28daead18e81f59a51582dded0f2b46b6b5dca995b6bd72c"
    assert ref(ROOT/POLICY)["sha256"]=="654d464d44856b3ba895d14230e8bf729725b060d5edde5ef181a843152b837f"
    with ZipFile(PREV) as z:
        old_lock=z.read(LOCK);old_ws=z.read(WS);m=json.loads(old_lock)
        assert z.read(CTX)==(ROOT/CTX).read_bytes()
        for mod in (ROUTER,POLICY):assert m["added"][mod]==pin(z.read(mod))
    for mod in (ROUTER,POLICY):m["added"][mod]=ref(ROOT/mod)["sha256"]
    new_lock=(json.dumps(m,ensure_ascii=False,indent=2)+"\n").encode()
    existing=b'            spec.loader.exec_module(fixture)\n            sys.modules["workflow_fixture"]=fixture'
    replacement=b'            spec.loader.exec_module(fixture)\n            fixture.bind_source_connections(sys.modules["source_fixture"])\n            sys.modules["workflow_fixture"]=fixture'
    assert old_ws.count(existing)==old_ws.count(pin(old_lock).encode())==1
    ws=old_ws.replace(existing,replacement).replace(pin(old_lock).encode(),pin(new_lock).encode())
    return {ROUTER:(ROOT/ROUTER).read_bytes(),POLICY:(ROOT/POLICY).read_bytes(),LOCK:new_lock,WS:ws},old_lock,old_ws
def build():
    files,old_lock,old_ws=changed()
    write(LOCK,old_lock,files[LOCK]);write(WS,old_ws,files[WS])
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));from build import build as bundle
    bundle(PKG.parent,PREV,list(files))
    old,new=inventory(PREV),inventory(PKG);pin=lambda b:sha256(b).hexdigest()
    for pkg,t in ((PREV,old),(PKG,new)):
        with ZipFile(pkg) as z:t["inventory.json"]=pin(z.read("inventory.json"))
    rows=[dict(path=k,before=old.get(k),after=new.get(k),status="equal" if new.get(k)==old.get(k) else "changed") for k in sorted(old.keys()|new.keys())]
    diffs=[r["path"] for r in rows if r["status"]!="equal"]
    assert set(diffs)==set(files)|{"inventory.json"}
    save(OUT/"impact.json",dict(registered_at=now(),candidate=ref(PKG),parent=ref(PREV),build=ref(PKG.with_name("build.json")),members=rows,changed=diffs,
        policy_contract=ref(BASE/"evaluation/policy-purpose-024/integration-contract.json"),earlier_windows_failure=ref(BASE/"release-022/reviewed-shutdown/run-001/execution.json"),
        scope="Only selected one-decision policy metadata and the historical source fixture connection owner are changed. The historical compositor assigns its own explicitly closing SQLite provider to the frozen fixture. Normal native database and original historical schema bytes are preserved."))
if __name__=="__main__":build()

