"""Integrate only the development-qualified multiline block ordering into release 035."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CHOICES,LOCK,WS,ROOT,paths,ref,write
from verify_system_reuse import read
from verify_system_root_causes_025 import immutable

AREA,ZIP=paths("036")
_,PARENT=paths("035")
_,LOCAL_BASIS=paths("034")
DEVELOPMENT=AREA.parent/"remediation-034/block-order-development"
HOST="tests/context/native_model.py"
BACKUP=Path(LOCK).with_name("reviewed_native_model.py").as_posix()
EXPECTED="9d247282c63734f547b118afec6f0677ff9421385a9d8cceb004ea42d2297205"


def pin(data):return sha256(data).hexdigest()


def edits(bundle,old,new):
    source=bundle.read(LOCK);lock=json.loads(source)
    assert lock["added"][CHOICES]==pin(old)
    lock["added"][CHOICES]=pin(new)
    updated=(json.dumps(lock,ensure_ascii=False,indent=2)+"\n").encode()
    launcher=bundle.read(WS);previous=pin(source).encode()
    assert launcher.count(previous)==1
    return {CHOICES:new,LOCK:updated,WS:launcher.replace(previous,pin(updated).encode())}


def build():
    first=read(DEVELOPMENT/"independent-review.json")
    peer=read(DEVELOPMENT/"review.json")
    assert first["eligible_for_subsequent_candidate"] and peer["eligible_for_next_isolated_candidate"]
    assert peer["suggested_exact_change"]["new_sha256"]==EXPECTED
    assert ref(PARENT)["sha256"]=="45688ce1ad9672a448157696d232335709adc358e992f4e423d841bdc570e9c1"
    with ZipFile(PARENT) as parent,ZipFile(LOCAL_BASIS) as local:
        before=parent.read(CHOICES);assert before==local.read(CHOICES)
        old=b"    if expanded and not sectioned:\n";assert before.count(old)==1
        changed=before.replace(old,b"    if expanded and not sectioned and compact:\n");assert pin(changed)==EXPECTED
        packaged=edits(parent,before,changed);worktree=edits(local,before,changed)
        prior_lock=json.loads(parent.read(LOCK));updated=json.loads(packaged[LOCK])
        assert updated["replacements"][HOST]==prior_lock["replacements"][HOST]
        historical=pin(parent.read(BACKUP));active=pin(parent.read(HOST))
        assert prior_lock["replacements"][HOST]["reviewed_sha256"]==historical!=active
        assert pin((ROOT/HOST).read_bytes())==historical and HOST not in json.loads(worktree[LOCK])["replacements"]
        for path,new in worktree.items():write(path,local.read(path),new)
    AREA.mkdir(parents=True,exist_ok=True)
    if not ZIP.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import build as pack
        with TemporaryDirectory(dir=AREA) as tmp:
            root=Path(tmp);source=root/"payload"
            for name,data in packaged.items():
                file=source/name;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(data)
            pack.ROOT=source;pack.build(root/"candidate",PARENT,list(packaged))
            (root/"candidate").rename(ZIP.parent)
    built=ZIP.with_name("build.json");summary=read(built)
    assert summary["previous"]==ref(PARENT)["sha256"] and summary["candidate_sha256"]==ref(ZIP)["sha256"]
    assert {row["path"]:row["after"] for row in summary["changed"]}=={k:pin(v) for k,v in packaged.items()}
    with ZipFile(ZIP) as formal:
        assert pin(formal.read(HOST))==active and pin(formal.read(BACKUP))==historical
    return immutable(AREA/"impact.json",dict(candidate=ref(ZIP),parent=ref(PARENT),build=ref(built),builder=ref(Path(__file__)),
        development=ref(DEVELOPMENT/"review.json"),second_recalculation=ref(DEVELOPMENT/"independent-review.json"),
        pairing_correction=ref(DEVELOPMENT/"pair-count-correction.json"),changed_product_member=CHOICES,product_sha256=EXPECTED,
        package_pins={k:pin(v) for k,v in packaged.items()},workspace_pins={k:pin(v) for k,v in worktree.items()},
        host_replacement=active,reviewed_host_backup=historical,workspace_historical_host=ref(ROOT/HOST),
        scope="Parent 035 with one change to ordinary expanded, non-compact, non-sectioned choice rendering and the two corresponding pins. Its reference-host replacement and archival copy are retained. The local tree uses the corresponding pins for its own independent original test host."))


if __name__=="__main__":print(build())
