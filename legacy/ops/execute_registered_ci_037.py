"""Run the admitted local CI build with Buildbot's native worker-preparation step included."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_buildbot_reference_037 as windows
import run_reference_ci_037 as engine

SELF=Path(__file__).resolve()
STEPS=[("worker_preparation",0),("publish-and-rollback",0),("independent-recipient-readback",0)]


def physical(database):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        assert db.execute("select results from builds where complete_at is not null").fetchall()==[(0,)]
        assert db.execute("select name,results from steps order by number").fetchall()==STEPS


if __name__=="__main__":
    engine.configure=windows.configure
    engine.SELF=SELF
    if sys.argv[1]=="controller":
        folder=Path(sys.argv[2]).resolve()
        try:engine.controller(folder)
        finally:physical(folder/"state.sqlite")
    else:
        from verify_system_reuse import ref
        from verify_system_root_causes_025 import immutable
        test=engine.AREA/"smoke/002"
        physical(test/"ci.sqlite")
        immutable(engine.AREA/"job-contract.json",dict(driver=ref(SELF),engine=ref(Path(engine.__file__)),windows_driver=ref(Path(windows.__file__)),
            runtime=ref(engine.AREA/"windows-worker.json"),probe=ref(test/"registration.json"),probe_database=ref(test/"ci.sqlite"),
            failed_harness=ref(test/"controller.log"),required_steps=STEPS,planned_attempt="run/001",
            independent_readback=ref(SELF.with_name("verify_reference_ci_037.py")),
            decision="The engine completed the probe. The preflight harness omitted the automatically inserted worker_preparation step. Require all three native steps with result zero."))
        print(engine.run(sys.argv[2],False))
