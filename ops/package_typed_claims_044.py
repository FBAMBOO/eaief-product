"""Build the source-format candidate and verify its full archive against its committed sources."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_claim_delivery_042 import CHECK, CONTEXT, LOCK, WS
from package_claim_lifecycle_043 import AREA as PARENT
from register_typed_development_044 import AREA, register
from system_choice_regression_025 import stamp
from verify_system_reuse import ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable

COMMIT="8609b6696baf4a88b456b54c7e9062fd47477404"
RECORDS="src/eaief/context/claim_records.py"


def build():
    design=register()
    parent=ref(PARENT/"subject.json")
    old=read(checked(parent))["candidate"]
    archive=checked(old)
    files=(CONTEXT,CHECK,RECORDS)
    members={p:subprocess.check_output(["git","show",COMMIT+":"+p],cwd=ROOT) for p in files}
    hashes={p:sha256(b).hexdigest() for p,b in members.items()}
    with ZipFile(archive) as previous:
        lock=previous.read(LOCK)
        spec=json.loads(lock)
        entry=previous.read(WS)
        assert spec["replacements"][CONTEXT]["development_sha256"]==sha256(previous.read(CONTEXT)).hexdigest()
        assert spec["added"][CHECK]==sha256(previous.read(CHECK)).hexdigest() and RECORDS not in previous.namelist()
    spec["replacements"][CONTEXT]["development_sha256"]=hashes[CONTEXT]
    spec["added"].update({p:hashes[p] for p in (CHECK,RECORDS)})
    members[LOCK]=(json.dumps(spec,ensure_ascii=False,indent=2)+"\n").encode()
    pin=sha256(lock).hexdigest().encode()
    assert entry.count(pin)==1
    members[WS]=entry.replace(pin,sha256(members[LOCK]).hexdigest().encode())
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import build as builder
    dest=AREA/"candidate"
    if not dest.exists():
        with TemporaryDirectory(prefix="eaief-format-044-") as scratch:
            builder.ROOT=Path(scratch)
            for name,body in members.items():
                path=builder.ROOT/name
                path.parent.mkdir(exist_ok=True,parents=True)
                path.write_bytes(body)
            builder.build(dest,archive,list(members))
    product=ref(dest/"EAIEF-REF.zip")
    with ZipFile(archive) as a, ZipFile(checked(product)) as b:
        before=json.loads(a.read("inventory.json")); after=json.loads(b.read("inventory.json"))
        assert set(after)==set(before)|{RECORDS} and {k for k in after if after[k]!=before.get(k)}==set(members)
        assert a.testzip() is None and b.testzip() is None and all(sha256(b.read(k)).hexdigest()==v for k,v in after.items())
        assert all(b.read(p)==data for p,data in members.items())
    subject=AREA/"subject.json"
    return immutable(subject,dict(registered_at=read(subject)["registered_at"] if subject.exists() else stamp(),
        program=ref(Path(__file__).resolve()),protocol=design,parent=parent,previous_archive=old,candidate=product,
        generator=ref(Path(builder.__file__)),build=ref(dest/"build.json"),commit=COMMIT,product_members=hashes,
        trigger="Unbound 043 delivery passed assertions on role-specific records in the disclosed 14B panel.",
        scope="Authorized typed source formats and mandatory evidence grants in the ordinary product delivery path."))


if __name__=="__main__":
    print(build())
