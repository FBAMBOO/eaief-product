"""Seal the reference build with registered report parameters and the receiver subscription."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from package_isolated import put

OLD=ROOT/"evidence/reference-revision/20261130/reference-product-001/EAIEF-REF.zip"
CHANGE=("adapters/analytics/periods.py","integrations/20261130/analysis-workspace/workspace.py",
        "adapters/engineering/__init__.py","adapters/engineering/build.py","adapters/engineering/verify.py",
        "adapters/engineering/policy.sql","adapters/engineering/subscription.sql")

INSPECTOR="integrations/20261130/context-inspector/"
REBIND=[INSPECTOR+name for name in ("development-components.json","workspace.py")]+[
    INSPECTOR+"reviewed_engineering/"+name for name in ("__init__.py","build.py","verify.py","inputs.json","policy.sql")]

def build(folder,previous=OLD,changed=CHANGE):
    pin=lambda x:sha256(x).hexdigest()
    assert pin(previous.read_bytes())==json.loads(previous.with_name("build.json").read_bytes())["candidate_sha256"]
    folder.mkdir(parents=True,exist_ok=False)
    output=folder/"EAIEF-REF.zip"
    with ZipFile(previous) as before,ZipFile(output,"x") as after:
        original=json.loads(before.read("inventory.json")); inventory={};delta=[];unchanged={}
        for k in sorted(set(original)|set(changed)):
            old_entry=before.read(k) if k in original else None
            assert old_entry is None or pin(old_entry)==original[k]
            content=(ROOT/k).read_bytes() if k in changed else old_entry
            check=pin(content);inventory[k]=check
            if check!=original.get(k):delta.append(dict(path=k,before=original.get(k),after=check))
            else:unchanged[k]=check
            put(after,k,content)
        assert {r["path"] for r in delta}==set(changed)
        put(after,"inventory.json",(json.dumps(inventory,sort_keys=True,indent=2)+"\n").encode())
    with ZipFile(output) as z:
        assert z.testzip() is None and set(z.namelist())==set(inventory)|{"inventory.json"}
        assert all(pin(z.read(k))==v for k,v in inventory.items())
    result=dict(previous=pin(previous.read_bytes()),candidate_sha256=pin(output.read_bytes()),files=len(inventory),
                changed=delta,byte_identical=unchanged,generator_sha256=pin(Path(__file__).read_bytes()))
    (folder/"build.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(result["candidate_sha256"])

if __name__=="__main__":
    if len(sys.argv)>2:
        changes=["adapters/engineering/build.py",INSPECTOR+"development-components.json",INSPECTOR+"workspace.py"] if sys.argv[3:]==["renderer"] else REBIND
        build(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),changes)
    else:
        build(Path(sys.argv[1]).resolve())
