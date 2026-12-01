"""Run from a fresh extraction of the four-profile SIM handoff archive."""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT=Path(__file__).resolve().parent

if __name__=="__main__":
    manifest=json.loads((ROOT/"inventory.json").read_bytes())
    for name,pin in manifest["files"].items():
        if sha256((ROOT/name).read_bytes()).hexdigest()!=pin:
            raise ValueError("Handoff member changed "+name)
    if sys.version.split()[0]!=manifest["runtime"]["python"] or sqlite3.sqlite_version!=manifest["runtime"]["sqlite"]:
        raise ValueError("Python or SQLite runtime changed")
    for name,data in manifest["runtime"]["packages"].items():
        if version(name)!=data["version"]:raise ValueError("Dependency changed "+name)
    out=Path(sys.argv[1]).resolve()
    subprocess.run([sys.executable,"-I","-B","-X","utf8",ROOT/"integrations/20261130/system-integration/operations.py",
                    "deploy",ROOT,ROOT,out],check=True)
    rows=json.loads((out/"checks.json").read_bytes())
    assert len(rows)==64 and all(row["passed"] for row in rows)
    print("Verified four local profiles and 64 observations.")
