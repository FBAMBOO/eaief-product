"""Copy sealed, scoped experiment inputs to a fresh local run directory."""
import argparse
import hashlib
import io
from pathlib import Path, PurePosixPath
import zipfile

PIN="531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604"
def stage(archive, output):
    blob=archive.read_bytes()
    if hashlib.sha256(blob).hexdigest()!=PIN: raise ValueError("unknown E3 archive")
    output.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(io.BytesIO(blob)) as e3:
        with zipfile.ZipFile(io.BytesIO(e3.read("EAIEF_F2_E3_zh/baseline/EAIEF_F2_E2_zh.zip"))) as e2:
            for tag,z,scopes in [
                ("E2",e2,("p05/","review/p05/","review/reasoning/","reasoning/","context/","evaluation/")),
                ("E3",e3,("p05/","review/panel4/evaluate.py","review/panel5/","review/panel8/",
                          "review/gate/check-gate.py","governance/retention_and_revocation_experiment.py","integration/evidence-final-v8/runtime.json"))]:
                for item in z.infolist():
                    part=item.filename.split("/",1)[1]
                    if item.is_dir() or not part.startswith(scopes): continue
                    p=PurePosixPath(part)
                    if p.is_absolute() or ".." in p.parts:raise ValueError(part)
                    dest=output/tag/part
                    dest.parent.mkdir(exist_ok=True,parents=True)
                    dest.write_bytes(z.read(item))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args();stage(a.archive,a.output)
