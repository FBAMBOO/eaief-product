"""Replay the native knowledge control for each registered arm and seed affected by the restore fix."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import RUN, atomic, decode, encoded, read, ref, require

OUT = RUN/"knowledge-impact-007"
PRODUCT = RUN/"reference-product-007/EAIEF-REF.zip"
PRIOR = RUN/"source-impact-006/registered-keys-006.jsonl.gz"
CONTROL = Path("tests/system/acceptance/synthetic/knowledge_controls.py")
INPUTS = ROOT/".runtime/verified"
TARGETS = {"T-AC-11","T-AC-15","T-AC-16"}


def main():
    prior = [json.loads(x) for x in gzip.decompress(PRIOR.read_bytes()).splitlines()]
    affected = [r for r in prior if r["task"] in TARGETS]
    groups = sorted({(r["variant"],r["seed"]) for r in affected})
    require(len(groups)==42 and len(affected)==126 and len(prior)==1008,"Invalid registered key population")
    registration = {"candidate":ref(PRODUCT),"predecessor_keys":ref(PRIOR),"harness":ref(ROOT/CONTROL),
                    "targets":sorted(TARGETS),"groups":groups,"basis":"Registered native knowledge consumer panel; prior model requests and responses keep their original versions."}
    OUT.mkdir(exist_ok=True)
    fixture = OUT/"registration.json"
    if fixture.exists():
        require(fixture.read_bytes()==encoded(registration),"Changed registered replay")
    else:
        atomic(fixture,encoded(registration))
    service = Path(gettempdir())/"e3q11a/service/python.exe"
    with TemporaryDirectory(prefix="eaief-k7-") as temp:
        home = Path(temp).resolve()
        with ZipFile(PRODUCT) as pack:
            for name,digest in json.loads(pack.read("inventory.json")).items():
                p = (home/name).resolve()
                require(p.is_relative_to(home),"Invalid member")
                b = pack.read(name)
                require(sha256(b).hexdigest()==digest,"Changed component "+name)
                p.parent.mkdir(exist_ok=True,parents=True)
                p.write_bytes(b)
        target = home/CONTROL
        target.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(ROOT/CONTROL,target)

        def run(group):
            variant, seed = group
            folder = OUT/(variant+"-"+str(seed))
            receipt = folder/"receipt.json"
            if not receipt.exists():
                folder.mkdir(exist_ok=True)
                with TemporaryDirectory(dir=home) as scratch:
                    raw = Path(scratch)/"raw"
                    started = datetime.now(timezone.utc).isoformat()
                    sub = subprocess.run([service,"-I","-B","-X","utf8",target,INPUTS,raw],cwd=home,
                                         capture_output=True,timeout=240)
                    if sub.returncode:
                        atomic(folder/("failure-"+sha256(sub.stderr).hexdigest()[:12]+".log"),sub.stderr)
                        raise RuntimeError("Knowledge control failed for "+folder.name)
                    checks = decode((raw/"checks.json").read_bytes())
                    require(all(c["passed"] and c["actual"]==c["expected"] for c in checks),"Failed native observation")
                    counts = Counter("T-AC-"+c["case"].split("-")[1][2:] for c in checks)
                    require(counts.keys()==TARGETS,"Incomplete case coverage")
                    atomic(folder/"checks.json",(raw/"checks.json").read_bytes())
                    atomic(receipt,encoded({"started":started,"ended":datetime.now(timezone.utc).isoformat(),
                        "candidate":registration["candidate"],"variant":variant,"seed":seed,"counts":dict(counts),
                        "observed":ref(folder/"checks.json")}))
            row = read(ref(receipt))
            require(row["candidate"]==registration["candidate"] and row["observed"]==ref(folder/"checks.json"),
                    "Changed execution record")
            return group,ref(receipt)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = dict(pool.map(run,groups))
    mappings = []
    for r in prior:
        group = (r["variant"],r["seed"])
        native = results[group] if r["task"] in TARGETS else None
        mappings.append({"task":r["task"],"variant":group[0],"seed":group[1],"native_007":native,
                         "prior_key_sha256":sha256(encoded(r)).hexdigest()})
    index = OUT/"registered-keys-007.jsonl.gz"
    raw = b"".join(json.dumps(m,sort_keys=True,separators=(",",":")).encode()+b"\n" for m in mappings)
    atomic(index,gzip.compress(raw,mtime=0))
    totals = Counter()
    for receipt in results.values():
        totals.update(read(receipt)["counts"])
    impact={"candidate":registration["candidate"],"registration":ref(fixture),"key_index":ref(index),
            "predecessor":ref(PRIOR),"registered_keys":1008,"rerun_keys":126,"physical_replays":42,
            "native_assertions":dict(totals),"retained_original_mappings":882,"new_model_inferences":0,
            "formal_business_scores":0,"scope":"Ordinary knowledge publish, withdrawal, retention and restore consumer controls. The separate latest-version regression exercises the specific correction."}
    atomic(OUT/"impact.json",encoded(impact))
    print(json.dumps(impact,ensure_ascii=False))


if __name__=="__main__":
    main()
