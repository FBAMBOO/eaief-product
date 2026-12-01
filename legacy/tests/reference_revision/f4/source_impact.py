"""Replay the directly affected metadata control against the sealed 006 distribution for each historical key."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import RUN, atomic, decode, encoded, ref, require
from hashlib import sha256

CANDIDATE = RUN/"reference-product-006/EAIEF-REF.zip"
OUT = RUN/"source-impact-006"
INDEX = ROOT/"evidence/revised-generic/20261130/f4/registered-keys.jsonl.gz"
HARNESS = Path("tests/system/acceptance/synthetic/source_lifecycle.py")

def now():
    return datetime.now(timezone.utc).isoformat()

def main():
    OUT.mkdir(exist_ok=True)
    with gzip.open(INDEX,"rt",encoding="utf8") as fp:
        keys=[json.loads(line) for line in fp]
    selected=[k for k in keys if k["task"]=="T-AC-02"]
    require(len(keys)==1008 and len(selected)==42, "Changed benchmark registration")
    registration=dict(at=now(),candidate=ref(CANDIDATE),original=ref(INDEX),harness=ref(ROOT/HARNESS),
        selection="The metadata S02 panel uses the changed scoped source class. No model inference or new business scores.",
        cells=[{k:r[k] for k in ("task","variant","seed","original_advisory_responses")} for r in selected])
    if (OUT/"registration.json").exists():
        original=decode((OUT/"registration.json").read_bytes())
        require(original==dict(registration,at=original["at"]),"Changed resumed registration")
    else:
        atomic(OUT/"registration.json",encoded(registration))
    with TemporaryDirectory(prefix="e4s6-") as tmp:
        home=Path(tmp).resolve()
        with ZipFile(CANDIDATE) as arch:
            for rel,digest in json.loads(arch.read("inventory.json")).items():
                path=(home/rel).resolve()
                require(path.is_relative_to(home),"Invalid distribution path")
                data=arch.read(rel);require(sha256(data).hexdigest()==digest,"Changed member")
                path.parent.mkdir(exist_ok=True,parents=True);path.write_bytes(data)
        (home/HARNESS.parent).mkdir(exist_ok=True,parents=True)
        shutil.copyfile(ROOT/HARNESS,home/HARNESS)
        shutil.copytree(ROOT/".runtime/verified",home/".runtime/verified",copy_function=os.link)
        def one(row):
            dest=OUT/(row["variant"]+"-"+str(row["seed"]))
            if dest.is_dir() and not (dest/"manifest.json").exists():
                dest=dest.with_name(dest.name+"-retry")
            started=None
            if not (dest/"manifest.json").exists():
                started=now()
                proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",home/HARNESS,dest],capture_output=True,cwd=home,timeout=240)
                dest.mkdir(exist_ok=True);(dest/"run.log").write_bytes(proc.stdout+proc.stderr)
                require(proc.returncode==0,"Source cell failed: "+dest.name)
            checks=decode((dest/"checks.json").read_bytes())
            require(all(x["passed"] and x["actual"]==x["expected"] for x in checks),"Source mismatch")
            manifest=decode((dest/"manifest.json").read_bytes())
            require(manifest["raw"]=={s:ref(dest/s)["sha256"] for s in ("checks.json","native.json")},"Retained record changed")
            return dict(variant=row["variant"],seed=row["seed"],retry_started=started,checked_at=now(),checks=len(checks),
                        native=ref(dest/"native.json"),outcomes=ref(dest/"checks.json"),original_advisory_responses=row["original_advisory_responses"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            cells=list(pool.map(one,selected))
    atomic(OUT/"readback.json",encoded(dict(at=now(),candidate=ref(CANDIDATE),keys=42,actual_assertions=sum(c["checks"] for c in cells),
          changes="S02 metadata ordinary read, revocation, native source lifecycle P/N/R. A separate 15-source-class regression covers the deletion-status capability and S13 event consumption.",cells=cells)))

if __name__=="__main__":
    main()
