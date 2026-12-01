"""Preserve Buildbot's job and give the native PostgreSQL child its normal, traversable launch directory."""
from contextlib import closing
import os
from pathlib import Path
import runpy
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import execute_registered_ci_037 as strict
import run_reference_ci_037 as engine

SELF=Path(__file__).resolve()


def configure(publish,oracle):
    assert Path(publish[5])==engine.PUBLISHER
    native=publish[:5]+[str(SELF),"publish",*publish[6:]]
    return strict.windows.configure(native,oracle)


if __name__=="__main__":
    if sys.argv[1]=="publish":
        os.chdir(engine.ROOT)
        sys.argv=[str(engine.PUBLISHER),*sys.argv[2:]]
        runpy.run_path(str(engine.PUBLISHER),run_name="__main__")
    elif sys.argv[1]=="controller":
        engine.configure=configure
        folder=Path(sys.argv[2]).resolve()
        try:engine.controller(folder)
        finally:strict.physical(folder/"state.sqlite")
    else:
        from verify_system_reuse import ref
        from verify_system_root_causes_025 import immutable
        old=engine.AREA/"run/001"
        with closing(sqlite3.connect((old/"ci.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("select name,results from steps order by number").fetchall()==[("worker_preparation",0),("publish-and-rollback",2)]
        errors=sorted((old/"native").glob("group-*/diagnostic.txt"))
        assert errors and all("The current directory is invalid" in p.read_text(encoding="utf8",errors="replace") for p in errors)
        immutable(engine.AREA/"run-002-binding.json",dict(attempt="run/002",program=ref(SELF),base=ref(Path(engine.__file__)),
            prior_contract=ref(engine.AREA/"job-contract.json"),prior=ref(old/"registration.json"),failed_database=ref(old/"ci.sqlite"),
            failed_trace=ref(old/"controller.log"),errors=[ref(p) for p in errors],operation="Launch the very same signed report publisher from the product source directory. Its temporary database service, outputs, candidate and CI scheduler remain isolated."))
        engine.SELF=SELF
        print(engine.run("002",False))
