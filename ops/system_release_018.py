"""Merge the sealed 017 trust reader and the reviewed A03/A05 corrections into the reference package."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/"evidence/system-revision/005"
OLD=RUN/"release-017/candidate/EAIEF-REF.zip"
NEW=RUN/"release-018/candidate"
INS=Path("integrations/20261130/context-inspector")
REL="src/eaief/relations/__init__.py"
PROFILE="src/eaief/gates/profiles/__init__.py"
WORKSPACE=INS/"workspace.py"
MANIFEST=INS/"development-components.json"
REVIEWED="src/eaief/relations/reviewed_relations.py"


def pin(raw):return sha256(raw).hexdigest()


def write(relative,original,expected):
    path=ROOT/relative
    if path.exists() and path.read_bytes() not in (original,expected):raise ValueError("Unexpected concurrent edit: "+str(relative))
    path.write_bytes(expected)


def build():
    assert pin(OLD.read_bytes())=="3d4f3395380a16b46cc3d2256ec94dbd38f3388e0df63c78a32bbdb792f568d9"
    with ZipFile(OLD) as z:
        raw=z.read(MANIFEST.as_posix());manifest=json.loads(raw)
        base=z.read(WORKSPACE.as_posix())
        relation=z.read(REL)
        assert pin(relation)=="b0e6a9b4c5465769f6a6450a471801e64426691d6cac137c894819e9cac0b1f7"
    after={REL:"288ef2e5ba72ae32b5a6866fa7ca9c159931a818bae7cf1903d029f00b82a118",PROFILE:"cd7c352515afd2ed240eab5fb41651638035bc91d8910326462fc2fd0eb1e410"}
    assert all(pin((ROOT/name).read_bytes())==expected for name,expected in after.items())
    frozen=json.loads((ROOT/"integrations/20261126/W12-T08-context-v2/build.json").read_bytes())["base_components"]
    assert frozen[REL]==pin(relation)
    manifest["replacements"][REL]=dict(module="eaief.relations",reviewed_file="../../../"+REVIEWED,
        reviewed_sha256=pin(relation),development_sha256=after[REL])
    manifest["replacements"][PROFILE]["development_sha256"]=after[PROFILE]
    new=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    assert base.count(pin(raw).encode())==1
    write(REVIEWED,b"",relation)
    write(MANIFEST,raw,new)
    write(WORKSPACE,base,base.replace(pin(raw).encode(),pin(new).encode()))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    from build import build as bundle
    bundle(NEW,OLD,[REL,PROFILE,REVIEWED,MANIFEST.as_posix(),WORKSPACE.as_posix(),"integrations/20261130/analysis-cases/analysis_trace.py",
                     "integrations/20261130/analysis-cases/run.py"])


if __name__=="__main__":build()
