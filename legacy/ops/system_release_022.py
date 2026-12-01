"""Merge the accepted scoped-context policy source and the archived-workspace DDL routing on 021."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_018 import write
from system_release_020 import LOCK,WS
from system_release_impact import inventory
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
OLD,PREV=paths("021");OUT,PKG=paths("022")
CTX="src/eaief/context/__init__.py";POLICY="src/eaief/context/policy.py"
ROUTER="integrations/20261130/context-inspector/reviewed_workflow.py"

def build():
    pin=lambda data:sha256(data).hexdigest();assert ref(PREV)["sha256"]=="8ad47354e8b08c758ba5803001fa315a044e6c2e24b2dae4e9922d9a03c7858a"
    assert ref(ROOT/CTX)["sha256"]=="c22faf3d41969aff4ea348a6567dccdae2038f12dd340856b61f63038ae5e459"
    assert ref(ROOT/POLICY)["sha256"]=="7918d85e98f6bcc099873729a85c8e6d6d11a191b881df3200b0d507ff77a3df"
    obs=OLD/"actual-audit-ddl/run-001/execution.json"
    assert all(x["native_schema"]==["current"] for x in read(obs)["summary"].values())
    with ZipFile(PREV) as z:
        prev_source=z.read(CTX);old_lock=z.read(LOCK);old_ws=z.read(WS);manifest=json.loads(old_lock)
        assert manifest["replacements"][CTX]["development_sha256"]==pin(prev_source)
    manifest["replacements"][CTX]["development_sha256"]=ref(ROOT/CTX)["sha256"]
    for path in (POLICY,ROUTER):
        assert path not in manifest["added"];manifest["added"][path]=ref(ROOT/path)["sha256"]
    new_lock=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    src=old_ws.decode("utf8");anchors={
        '    if not reviewed:files.update({ROOT/path:pin for path,pin in revision["added"].items()})':
        '''    router_name="integrations/20261130/context-inspector/reviewed_workflow.py"
    router=ROOT/router_name
    if reviewed:files[router]=revision["added"][router_name]
    else:files.update({ROOT/path:pin for path,pin in revision["added"].items()})''',
        '    return revision\n':
        '''    fixture=sys.modules.get("workflow_fixture")
    if reviewed:
        if fixture is None:
            spec=importlib.util.spec_from_file_location("workflow_fixture",router)
            fixture=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fixture)
            sys.modules["workflow_fixture"]=fixture
        elif Path(fixture.__file__).resolve()!=router:
            raise RuntimeError("Start the selected workspace build in its own process")
    elif fixture is not None and Path(fixture.__file__).resolve()==router:
        raise RuntimeError("Start the selected workspace build in its own process")
    return revision
''',
        pin(old_lock):pin(new_lock)}
    for start,end in anchors.items():assert src.count(start)==1;src=src.replace(start,end)
    write(LOCK,old_lock,new_lock);write(WS,old_ws,src.encode("utf8"))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));from build import build as bundle
    bundle(PKG.parent,PREV,[CTX,POLICY,ROUTER,LOCK,WS])
    old,new=inventory(PREV),inventory(PKG)
    for path,rows in ((PREV,old),(PKG,new)):
        with ZipFile(path) as z:rows["inventory.json"]=pin(z.read("inventory.json"))
    members=[dict(path=k,before=old.get(k),after=new.get(k),status="equal" if new.get(k)==old.get(k) else ("added" if k not in old else "changed")) for k in sorted(old.keys()|new.keys())]
    changed=[r["path"] for r in members if r["status"]!="equal"];assert set(changed)=={CTX,POLICY,ROUTER,LOCK,WS,"inventory.json"}
    save(OUT/"impact.json",dict(registered_at=now(),candidate=ref(PKG),parent=ref(PREV),build=ref(PKG.with_name("build.json")),
        native_021_history_discrepancy=ref(obs),changed=changed,members=members,context_effect="ContextService automatic policy selection and epoch serialization changed; remeasure public routes carrying typed policy documents.",
        historical_effect="The nine- and eight-view historical composers pass the two archived DDL files to the original unmodified workflow fixture in their clean process. Normal PostgreSQL schema/bootstrap and native audit cleanup source are byte-identical to 021."))
if __name__=="__main__":build()

