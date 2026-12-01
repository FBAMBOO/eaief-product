"""Run the complete frozen 030 gate with literal UTF-8 tokenization in a separately sealed package."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from package_isolated import put
import system_retrieval_gate_031 as core
from system_choice_operations_025 import freeze,trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=trial.BASE/"remediation-033/literal-030"
AREA=BASE/"gate"
ZIP=BASE/"candidate/EAIEF-REF.zip"
PREVIOUS=core.reference.AREA
PARENT=core.reference.ZIP
MEMBER="tests/context/native_model.py"
OLD=b'"--stdin","--ids","--no-bos"'
NEW=b'"--stdin","--ids","--no-bos","--no-escape"'


def build():
    score=read(trial.BASE/"remediation-030/review/overall-gate.json")
    assert score["candidate"]==ref(PARENT)
    with ZipFile(PARENT) as prior:
        manifest=json.loads(prior.read("inventory.json"))
        raw=prior.read(MEMBER)
        assert raw.count(OLD)==1 and NEW not in raw and sha256(raw).hexdigest()==manifest[MEMBER]
        literal=raw.replace(OLD,NEW)
        manifest[MEMBER]=sha256(literal).hexdigest()
        if not ZIP.exists():
            ZIP.parent.mkdir(parents=True,exist_ok=True)
            tmp=ZIP.with_suffix(".tmp")
            with ZipFile(tmp,"w") as archive:
                for name in sorted(manifest):
                    body=literal if name==MEMBER else prior.read(name)
                    assert sha256(body).hexdigest()==manifest[name]
                    put(archive,name,body)
                put(archive,"inventory.json",(json.dumps(manifest,sort_keys=True,indent=2)+"\n").encode())
            tmp.replace(ZIP)
    with ZipFile(ZIP) as archive:
        assert archive.testzip() is None and set(archive.namelist())==set(manifest)|{"inventory.json"}
        assert json.loads(archive.read("inventory.json"))==manifest and all(sha256(archive.read(p)).hexdigest()==h for p,h in manifest.items())
    return immutable(BASE/"candidate/build.json",dict(parent=ref(PARENT),candidate=ref(ZIP),member=MEMBER,
        before=sha256(raw).hexdigest(),after=manifest[MEMBER],identical_other_members=len(manifest)-1,
        program=ref(Path(__file__).resolve()),scope="030 source renderer and original receiver, changing only CLI escape handling on UTF-8 stdin."))


def register():
    package=build();area=AREA
    original=ref(PREVIOUS/"registration.json");parent=read(checked(original))
    public=read(checked(parent["public_metadata"]))
    area.mkdir(parents=True,exist_ok=True)
    freeze(area/"public-task-metadata.json",public)
    for mode in core.reference.MODES:
        (area/mode).mkdir(exist_ok=True)
    f=area/"registration.json"
    freeze(f,dict(parent,registered_at=read(f)["registered_at"] if f.exists() else trial.stamp(),candidate=ref(ZIP),
        driver=ref(Path(__file__).resolve()),product_build=package,parent_protocol=original,previous_gate=ref(PREVIOUS/"end.json"),
        source_execution=ref(Path(core.reference.__file__).resolve()),shared_driver=ref(Path(core.__file__).resolve()),
        public_metadata=ref(area/"public-task-metadata.json"),
        method="Use native receipts to compare the rendered source and the actual model echo. Both arms use literal UTF-8 tokenization. Compare all original keys at their original source/budget/model and score against the original 24-cluster -5pp rule. Preserve earlier receipts; the experimental subject is the separately pinned package."))
    return f,public


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        mode,home,index=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4])
        with ZipFile(ZIP) as z:
            assert (home/MEMBER).read_bytes()==z.read(MEMBER)
        core.reference.AREA,core.reference.ZIP=AREA,ZIP
        core.reference.worker(mode,home,index)
    else:
        core.AREA,core.ZIP,core.SELF,core.register=AREA,ZIP,Path(__file__).resolve(),register
        core.run()
