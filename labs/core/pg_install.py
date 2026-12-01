"""Prepare a private copy of the baseline's EDB distribution. Omit management tools."""
import hashlib
import os
from pathlib import Path
import sys
from zipfile import ZipFile
p=Path(sys.argv[1])
target=Path(sys.argv[2])
assert not target.exists()
with p.open("rb") as f:
    if hashlib.file_digest(f,"sha256").hexdigest()!="add1de261b150e6923266abee293f05050795e73f5356158aee4221a2170c073":
        raise ValueError("PG binary archive digest differs")
with ZipFile(p) as z:
    for n in z.namelist():
        if n.startswith(("pgsql/bin/","pgsql/lib/","pgsql/share/")):
            assert (target/n).resolve().is_relative_to(target.resolve())
            z.extract(n,target)
