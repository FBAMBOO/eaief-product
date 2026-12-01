"""Bind the Windows worker dependency, loopback transport and Buildbot result-row check."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_reference_ci_037 as original

SELF=Path(__file__).resolve()
base_config=original.configure


def configure(publish,oracle):
    cfg=base_config(publish,oracle)
    cfg["protocols"]={"pb":{"port":"tcp:0:interface=127.0.0.1"}}
    return cfg


def main():
    original.configure=configure
    original.SELF=SELF
    if sys.argv[1]=="controller":
        folder=Path(sys.argv[2]).resolve()
        try:
            original.controller(folder)
        finally:
            with closing(sqlite3.connect(folder/"state.sqlite")) as db:
                assert db.execute("select results from builds where complete_at is not null").fetchall()==[(0,)]
                assert db.execute("select name,results from steps order by number").fetchall()==[
                    ("publish-and-rollback",0),("independent-recipient-readback",0)]
    else:
        from verify_system_root_causes_025 import immutable
        from verify_system_reuse import checked,ref
        smoke=sys.argv[1]=="smoke"
        old=original.AREA/"smoke/001"
        with closing(sqlite3.connect((old/"ci.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("select count(*) from builds").fetchone()==(0,)
        [p]=json.loads((original.TOOLS/"windows-supply.json").read_bytes())["install"]
        assert p["metadata"]["name"].lower()=="pywin32"
        retry=immutable(original.AREA/"windows-worker.json",dict(driver=ref(SELF),initial_driver=ref(Path(original.__file__)),
            failed_preflight=ref(old/"end.json"),trace=ref(old/"controller.log"),database=ref(old/"ci.sqlite"),
            measured_initial_builds=0,dependency=dict(name="pywin32",version=p["metadata"]["version"],
                sha256=p["download_info"]["archive_info"]["hashes"]["sha256"],wheel=p["download_info"]["url"]),
            determination="The first preflight exited with zero scheduled builds. Require both physical step rows even when the controller exits 0."))
        checked(retry)
        print(original.run(sys.argv[2],smoke))


if __name__=="__main__":main()
