"""Build a separate research distribution from 036 with its normal ContextService delivery path."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import LOCK, WS
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable
from system_choice_regression_025 import stamp

AREA=OUT.parent/"remediation-042/post-generation"
CONTEXT="src/eaief/context/__init__.py"
CHECK="src/eaief/context/claim_delivery.py"


def build():
    source=ref(OUT.parent/"release-036/candidate/EAIEF-REF.zip")
    dest=AREA/"candidate"
    subject=AREA/"subject.json"
    if subject.exists():
        old=read(subject)
        for item in [old["candidate"],old["build"],old["generator"],*old["product"].values()]:
            checked(item)
        return ref(subject)
    AREA.mkdir(parents=True,exist_ok=True)
    with ZipFile(checked(source)) as archive:
        lock=archive.read(LOCK)
        entry=archive.read(WS)
        spec=json.loads(lock)
        assert spec["replacements"][CONTEXT]["development_sha256"]==sha256(archive.read(CONTEXT)).hexdigest()
        assert CHECK not in archive.namelist()
    inputs={p:ref(ROOT/p) for p in (CONTEXT,CHECK)}
    spec["replacements"][CONTEXT]["development_sha256"]=inputs[CONTEXT]["sha256"]
    spec["added"][CHECK]=inputs[CHECK]["sha256"]
    new_lock=(json.dumps(spec,ensure_ascii=False,indent=2)+"\n").encode()
    before=sha256(lock).hexdigest().encode()
    assert entry.count(before)==1
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import build as builder
    with TemporaryDirectory(prefix="eaief-claim-candidate-") as private:
        root=Path(private)
        for p,data in {CONTEXT:checked(inputs[CONTEXT]).read_bytes(),CHECK:checked(inputs[CHECK]).read_bytes(),
                LOCK:new_lock,WS:entry.replace(before,sha256(new_lock).hexdigest().encode())}.items():
            member=root/p
            member.parent.mkdir(exist_ok=True,parents=True)
            member.write_bytes(data)
        builder.ROOT=root
        builder.build(dest,checked(source),[CONTEXT,CHECK,LOCK,WS])
    return immutable(subject,dict(registered_at=stamp(),program=ref(Path(__file__).resolve()),generator=ref(Path(builder.__file__)),
        parent=source,candidate=ref(dest/"EAIEF-REF.zip"),build=ref(dest/"build.json"),product=inputs,
        failure=ref(OUT.parent/"remediation-041/identity-regression/meaning-review.json"),
        reference=ref(OUT.parent/"remediation-041/row-index/upstream-review.json"),
        trigger="041 returned substantive assertions on other-pair records despite an explicit empty exact-row index; with only the wrong pair's final record, the 7B baseline also frequently changed a correct answer to an error.",
        expectation="Before delivery, each supported assertion must have a current, final, same-subject witness. Preserve the unmodified model response in the restricted receiver; hold contradictory, unbound, withdrawn and insufficient claims. Measure valid positives and false abstentions independently.",
        scope="Separate local 036 prompt, 7B and downstream verifier trial. Normal caller-visible ContextService.deliver is under test. Frozen F4 reference, matrix admission and research on the 042 retrieval projection each retain their own dispositions."))


if __name__=="__main__":
    print(build())
