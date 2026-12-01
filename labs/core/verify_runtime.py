"""Verify each immutable file in the runtime inventory for one specific candidate."""
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

repo=Path(__file__).resolve().parents[2]
task,inputs=sys.argv[1],Path(sys.argv[2]).resolve()
cache=Path(os.environ["TEMP"])
roots={"core314":cache/"e3q11a/core","service314":cache/"e3q11a/service","info314":cache/"e3q11b/info","service312-venv":cache/"eaief_e2_service/venv",
       "node24":cache/"e3-node-v24.22.3","node-packages":cache/"eaief_e2_service/npm","pg16":inputs.parent/"core-pg/pgsql",
       "psf-embed":cache/"eaief_e2_cpython_supply/python-3.14.10-embed-amd64.zip","otelcol":cache/"eaief_e2_service/bins/otelcol.exe",
       "host-python":Path(sys.executable)}
for profile,module in (("pywin32-launcher","win32security"),("pywin32-process","win32process"),("pywin32-api","win32api"),("pywin32-event","win32event")):
    found=importlib.util.find_spec(module)
    if found is not None:roots[profile]=Path(found.origin)
subject=json.loads((repo/f"evidence/{task}/001/subject.json").read_bytes())
def check_file(p,want):
    with p.open("rb") as f:actual=hashlib.file_digest(f,"sha256").hexdigest()
    if actual!=want:raise ValueError(f"File differs: {p}")
for root,pins in ((repo,subject["source_files"]),(inputs,subject["frozen_baseline_coordinates"])):
    for path,want in pins.items():check_file(root/path,want)
for name,rec in subject["runtime_inventories"].items():
    root=roots[name];expected=set()
    with gzip.open(repo/rec["path"],"rb") as manifest:
        total=hashlib.sha256()
        for line in manifest:
            total.update(line);rel,digest,size=json.loads(line);expected.add(rel)
            path=root/rel if root.is_dir() else root
            check_file(path,digest)
    if total.hexdigest()!=rec["content_manifest_sha256"]:raise ValueError("Inventory differs: "+name)
    actual={p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts} if root.is_dir() else {root.name}
    if actual!=expected:raise ValueError("Unexpected files in "+name)
print(task,"baseline, candidate and environment pins matched")
