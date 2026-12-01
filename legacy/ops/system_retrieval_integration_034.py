"""Assemble the literal reference host and the reviewed lossless overflow layout above 033."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CHOICES, LOCK, ROOT, WS, paths, ref, write
from verify_system_reuse import checked, read
from verify_system_root_causes_025 import immutable

HOST="tests/context/native_model.py"
FRAME="src/eaief/context/framed_choice.py"
FOLDER,ZIP=paths("034")
_,PARENT=paths("033")
AREA=FOLDER.parent/"remediation-034"


def assemble(choice_sha,development):
    assert ref(PARENT)["sha256"]=="4e09921ccb0b57b4727b625a3064391279728580ae199f00dedadd1865b47cbd"
    proof=ref((ROOT/development).resolve())
    study=FOLDER.parent/"remediation-033/dictionary-literal-development"
    assert checked(proof)==study/"review/independent-admission.json"
    audit=read(checked(proof))
    capacity=read(study/"capacity.json")
    assert capacity["admission_recovery_criterion_met"] and capacity["roundtrip_inputs"]==capacity["inputs"]==327
    assert audit["prior_admissions_preserved"] and audit["native_truncations"]==0
    assert sum(g["withdrawn_zero"] for g in audit["groups"].values())==audit["historical_keys"]+audit["extra_controls"]==41
    host=AREA/"host-staging"/HOST
    assert ref(host)["sha256"]=="363e8df04a727846c5a67884ee75236491e925427d38738e36ab2751a1ababe5"
    development_plan=read(study/"registration.json")
    assert development_plan["candidate"]==audit["candidate"]==capacity["candidate"]
    with ZipFile(checked(development_plan["candidate"])) as pilot:
        choices,frame=pilot.read(CHOICES),pilot.read(FRAME)
        assert sha256(choices).hexdigest()==development_plan["changed_members"][CHOICES]==choice_sha
        assert sha256(frame).hexdigest()==development_plan["changed_members"][FRAME] and pilot.read(HOST)==host.read_bytes()
    with ZipFile(PARENT) as previous:
        lock,launcher=previous.read(LOCK),previous.read(WS)
        data=json.loads(lock)
        before=previous.read(CHOICES)
        assert data["added"][CHOICES]==sha256(before).hexdigest()!=choice_sha and FRAME not in previous.namelist()
    data["added"].update({CHOICES:choice_sha,FRAME:sha256(frame).hexdigest()})
    write(CHOICES,before,choices)
    write(FRAME,b"",frame)
    original=sha256(lock).hexdigest().encode()
    assert launcher.count(original)==1
    updated=(json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode()
    write(LOCK,lock,updated)
    write(WS,launcher,launcher.replace(original,sha256(updated).hexdigest().encode()))
    members={name:ROOT/name for name in (CHOICES,FRAME,LOCK,WS)}|{HOST:host}
    FOLDER.mkdir(parents=True,exist_ok=True)
    if not ZIP.parent.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        import build
        with TemporaryDirectory(dir=FOLDER) as temp:
            root=Path(temp);staged=root/"source"
            for name,source in members.items():
                dest=staged/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(source.read_bytes())
            build.ROOT=staged
            build.build(root/"candidate",PARENT,list(members))
            (root/"candidate").rename(ZIP.parent)
    built=ZIP.with_name("build.json")
    result=read(built)
    assert result["previous"]==ref(PARENT)["sha256"] and result["candidate_sha256"]==ref(ZIP)["sha256"]
    assert {r["path"]:r["after"] for r in result["changed"]}=={name:ref(p)["sha256"] for name,p in members.items()}
    return immutable(FOLDER/"impact.json",dict(parent=ref(PARENT),candidate=ref(ZIP),build=ref(built),builder=ref(Path(__file__).resolve()),
        host_source=ref(host),host_review=ref(AREA/"host-staging/member-review.json"),development=proof,product_sha256=choice_sha,
        scope="Literal source tokenization and lossless overflow encoding in the integrated reference package, with optional guarded choice host profile."))


if __name__=="__main__":
    pin=assemble(*sys.argv[1:]);print(read(checked(pin))["candidate"])
