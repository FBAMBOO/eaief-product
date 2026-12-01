"""Fingerprint the actual local distributions used by the isolated trials, including notices and native libraries."""
import concurrent.futures
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import sys

inp,out=map(lambda s:Path(s).resolve(),sys.argv[1:])
out.mkdir(parents=True,exist_ok=False);tmp=Path(os.environ["TEMP"])
roots={"core314":tmp/"e3q11a/core","service314":tmp/"e3q11a/service","info314":tmp/"e3q11b/info","service312-venv":tmp/"eaief_e2_service/venv",
       "node24":tmp/"e3-node-v24.22.3","node-packages":tmp/"eaief_e2_service/npm","pg16":inp.parent/"core-pg/pgsql",
       "psf-embed":tmp/"eaief_e2_cpython_supply/python-3.14.10-embed-amd64.zip","otelcol":tmp/"eaief_e2_service/bins/otelcol.exe",
       "host-python":Path(sys.executable),"pywin32-launcher":Path(__import__("win32security").__file__),
       "pywin32-process":Path(__import__("win32process").__file__),"pywin32-api":Path(__import__("win32api").__file__),
       "pywin32-event":Path(__import__("win32event").__file__)}
def inventory(item):
    name,root=item
    ds=hashlib.sha256();count=0;nbytes=0;notices=0
    with (out/(name+".jsonl.gz")).open("xb") as f,gzip.GzipFile(fileobj=f,mode="wb",mtime=0) as stream:
        paths=sorted(root.rglob("*")) if root.is_dir() else [root]
        for p in paths:
            if not p.is_file() or "__pycache__" in p.parts:continue
            with p.open("rb") as src:h=hashlib.file_digest(src,"sha256").hexdigest()
            path=p.relative_to(root).as_posix() if root.is_dir() else p.name
            b=(json.dumps([path,h,p.stat().st_size],ensure_ascii=False,separators=(",",":"))+"\n").encode()
            ds.update(b);stream.write(b);count+=1;nbytes+=p.stat().st_size
            if "licen" in p.name.lower() or "notice" in p.name.lower():notices+=1
    return name,dict(content_manifest_sha256=ds.hexdigest(),files=count,bytes=nbytes,license_or_notice_files=notices)
with concurrent.futures.ThreadPoolExecutor(4) as threads:index=dict(threads.map(inventory,roots.items()))
(out/"distributions.json").write_text(json.dumps(dict(target=platform.platform(),machine=platform.machine(),inventories=index,
    exclusion="runtime-generated __pycache__ only",path_order="Python Path sorted on Windows; SHA256 over decompressed UTF8 JSONL stream."),indent=2),"utf8")
