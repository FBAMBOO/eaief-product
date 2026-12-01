"""Stage the exact distributed code with only the external test inputs needed by the named replay."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from hashlib import sha256

ROOT=Path(__file__).resolve().parents[3]
CANDIDATE=ROOT/"evidence/reference-revision/20261130/reference-product-004/EAIEF-REF.zip"

def stage(home,mode):
    with ZipFile(CANDIDATE) as archive:
        index=json.loads(archive.read("inventory.json"))
        for key,expected in index.items():
            target=(home/key).resolve()
            assert target.is_relative_to(home)
            data=archive.read(key)
            assert sha256(data).hexdigest()==expected
            target.parent.mkdir(exist_ok=True,parents=True);target.write_bytes(data)
    shutil.copytree(ROOT/".runtime/verified",home/".runtime/verified",copy_function=os.link)
    def add(relative):
        target=home/relative
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True);target.hardlink_to(ROOT/relative)
    if mode=="trial":
        for name in ("matrix","engineering","admitted_report","candidate_env"):
            add(f"tests/reference_revision/f4/{name}.py")
        for rel in ("tests/system/acceptance/owner-local/reconcile.py","tests/system/acceptance/owner-local/read_daily.py","tests/reference_revision/pilot-fixture.json",
                    "evidence/reference-revision/20261130/f3-independent-seal-001/gold.json"):add(rel)
    elif mode=="T04":
        for name in ("matrix_business","matrix_cells"):add(f"integrations/20261130/system-integration/{name}.py")
        add("evidence/W12-T08/formal-context-v2-001/observations.json")
        for p in (ROOT/"tests/system/cases/CASE-04/oracle").glob("*.json"):add(p.relative_to(ROOT))
        for name in ("matrix","matrix-concise"):
            for f in ("registration.json","sources.sqlite","observations.sqlite"):add(f"evidence/isolated-development/20261130/{name}/{f}")
    else:raise ValueError(mode)

if __name__=="__main__":
    with TemporaryDirectory(prefix="eaief-ref-stage-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();stage(home,"T04")
        subprocess.run([sys.executable,"-I","-B","-X","utf8",home/"integrations/20261130/system-integration/matrix_business.py","T04",Path(sys.argv[1]).resolve()],cwd=home,check=True)
