"""Package the predeclared locator change for independent testing without changing the default tree."""
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_block_order_release_036 import edits
from system_release_025 import CHOICES,LOCK,WS,ROOT,paths,ref
from verify_system_reuse import read,checked
from verify_system_root_causes_025 import immutable

FOLDER,ZIP=paths("037")
_,PARENT=paths("035")
DEV=FOLDER.parent/"remediation-037/source-locator"


def build():
    study=ref(DEV/"review.json");grade=read(checked(study))
    assert grade["candidate"]==ref(PARENT) and grade["native_calls"]==544
    reg=read(checked(grade["registered"]));proposal=checked(reg["proposal"]).read_bytes()
    assert reg["proposal"]==grade["proposal"] and len(grade["criteria"])==5
    assert all(grade["criteria"].values())==grade["eligible_for_isolated_trial"]
    with ZipFile(PARENT) as parent:
        original=parent.read(CHOICES);assert sha256(original).hexdigest()==reg["members"][CHOICES]
        payload=edits(parent,original,proposal)
    FOLDER.mkdir(parents=True,exist_ok=True)
    if not ZIP.exists():
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import build as pack
        with TemporaryDirectory(dir=FOLDER) as temp:
            home=Path(temp);tree=home/"tree"
            for name,data in payload.items():
                p=tree/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
            pack.ROOT=tree;pack.build(home/"candidate",PARENT,list(payload))
            (home/"candidate").rename(ZIP.parent)
    manifest=read(ZIP.with_name("build.json"))
    assert {r["path"]:r["after"] for r in manifest["changed"]}=={k:sha256(v).hexdigest() for k,v in payload.items()}
    assert manifest["candidate_sha256"]==ref(ZIP)["sha256"] and manifest["previous"]==ref(PARENT)["sha256"]
    return immutable(FOLDER/"impact.json",dict(candidate=ref(ZIP),parent=ref(PARENT),build=ref(ZIP.with_name("build.json")),
        builder=ref(Path(__file__).resolve()),development=study,product_member=CHOICES,product_sha256=reg["proposal"]["sha256"],
        development_eligible=grade["eligible_for_isolated_trial"],disposition="ISOLATED_VALIDATION" if grade["eligible_for_isolated_trial"] else "DIAGNOSTIC_REPLAY_ONLY",
        scope="This isolated regression archive changes the ordinary reversible source-locator view and its two component pins. The stable default and formal acceptance subject are unaffected."))


if __name__=="__main__":print(build())
