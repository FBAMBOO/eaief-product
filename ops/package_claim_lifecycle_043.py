"""Package the tested lifecycle fix from its isolated Git revision onto the frozen 042 distribution."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_claim_delivery_042 import AREA as PARENT, CHECK, LOCK, WS
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable
from system_choice_regression_025 import stamp

AREA=OUT.parent/"remediation-043/claim-lifecycle"
COMMIT="1c00627c084dcf110fc73aa01d858ecd03b0101c"


def build():
    old=ref(PARENT/"subject.json")
    parent_archive=read(checked(old))["candidate"]
    archive=checked(parent_archive)
    source=subprocess.check_output(["git","show",COMMIT+":"+CHECK],cwd=ROOT)
    test="tests/context/claim_delivery_checks.py"
    test_bytes=subprocess.check_output(["git","show",COMMIT+":"+test],cwd=ROOT)
    digest=sha256(source).hexdigest()
    with ZipFile(archive) as z:
        lock=z.read(LOCK)
        workspace=z.read(WS)
        spec=json.loads(lock)
        previous=sha256(z.read(CHECK)).hexdigest()
        assert spec["added"][CHECK]==previous and previous!=digest
    spec["added"][CHECK]=digest
    new_lock=(json.dumps(spec,ensure_ascii=False,indent=2)+"\n").encode()
    old_pin=sha256(lock).hexdigest().encode()
    assert workspace.count(old_pin)==1
    members={CHECK:source,LOCK:new_lock,WS:workspace.replace(old_pin,sha256(new_lock).hexdigest().encode())}
    dest=AREA/"candidate"
    subject=AREA/"subject.json"
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import build as builder
    if not subject.exists():
        with TemporaryDirectory(prefix="eaief-claim-lifecycle-") as tmp:
            builder.ROOT=Path(tmp)
            for name,data in members.items():
                path=builder.ROOT/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
            builder.build(dest,archive,list(members))
    product=ref(dest/"EAIEF-REF.zip")
    with ZipFile(archive) as old_zip, ZipFile(checked(product)) as new_zip:
        a=json.loads(old_zip.read("inventory.json")); b=json.loads(new_zip.read("inventory.json"))
        assert old_zip.testzip() is None and new_zip.testzip() is None and a.keys()==b.keys()
        assert {k for k in a if a[k]!=b[k]}==members.keys()
        assert all(sha256(new_zip.read(k)).hexdigest()==v for k,v in b.items())
    return immutable(subject,dict(registered_at=read(subject)["registered_at"] if subject.exists() else stamp(),
        program=ref(Path(__file__).resolve()),parent=old,previous_archive=parent_archive,candidate=product,
        generator=ref(Path(builder.__file__)),build=ref(dest/"build.json"),commit=COMMIT,
        product_member=CHECK,member_sha256=digest,test_file=test,test_sha256=sha256(test_bytes).hexdigest(),
        trigger="An earlier valid final row was incorrectly delivered after an effective retraction or unknown status on that same pair.",
        scope="Post-generation lifecycle only. Identical native prompt and model members; no inferred model or release qualification."))


if __name__=="__main__":
    print(build())
