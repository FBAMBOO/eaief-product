"""Record installed component metadata without loading packages or exposing host environment variables."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

def digest(data):
    return hashlib.sha256(data).hexdigest()
items=[]
for dist in importlib.metadata.distributions():
    m=dist.metadata
    notices={}
    for path in dist.files or []:
        if path.name.lower().startswith(("license","notice","copying")) and dist.locate_file(path).is_file():
            notices[path.as_posix()]=digest(dist.locate_file(path).read_bytes())
    record=dist.read_text("RECORD")
    items.append(dict(name=m["Name"],version=dist.version,license=m.get("License-Expression") or m.get("License"),
            license_files=notices,record_sha256=digest(record.encode()) if record else None))
Path(sys.argv[1]).write_text(json.dumps(dict(python=sys.version,executable_sha256=digest(Path(sys.executable).read_bytes()),
    base_executable_sha256=digest(Path(sys._base_executable).read_bytes()),packages=sorted(items,key=lambda r:r["name"].lower())),indent=2),encoding="utf8")
