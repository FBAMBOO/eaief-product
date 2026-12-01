"""Independent restoration and authority tests on the documented controller."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops/deploy"))
from manager import Deployments, Denied, PROFILES, ROLES, digest, encode, initialize


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    cases=[]
    with TemporaryDirectory() as scratch:
        for i,profile in enumerate(PROFILES):
            dbfile=Path(scratch)/str(i)
            initialize(dbfile)
            def write(sql,values=()):
                with closing(sqlite3.connect(dbfile)) as db,db:
                    db.execute(sql,values)
            tenant="independent"
            write("INSERT INTO live(tenant,profile) VALUES(?,?)",(tenant,profile))
            tokens={r:os.urandom(16).hex() for r in ROLES.values()}
            for role,t in tokens.items():
                write("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",(digest(t.encode()),tenant,profile,role,role,int(time.time())+600))
            ctl=Deployments(dbfile,tenant,os.urandom(32))
            def call(verb,rev,payload=None):
                try:
                    return ctl.command(tokens[ROLES[verb]],profile,verb,rev,os.urandom(8).hex(),payload)
                except Denied as exc:
                    return str(exc)
            def test(label,actual,expected):
                cases.append(dict(profile=profile,case=label,actual=actual,expected=expected,passed=actual==expected))
            for rev in range(3):
                config=dict(PROFILES[profile],application_version=str(rev+1))
                for cmd in ("config_propose","config_validate","config_activate"):
                    call(cmd,rev,config)
                if rev==0:
                    snap=call("backup",1)["encrypted_snapshot_ref"]
            with closing(sqlite3.connect(dbfile)) as db:
                middle=db.execute("SELECT * FROM history WHERE revision=2").fetchone()
            write("DELETE FROM history WHERE revision=2")
            bad=call("restore_isolated",3,snap)
            if isinstance(bad,dict):
                bad=call("verify_restore",3,bad["isolation_ref"])
            test("missing intermediate replay revision withheld",isinstance(bad,str),True)
            write("INSERT INTO history VALUES(?,?,?,?,?)",middle)
            write("UPDATE history SET pin=? WHERE revision=2",("0"*64,))
            bad=call("restore_isolated",3,snap)
            if isinstance(bad,dict):
                bad=call("verify_restore",3,bad["isolation_ref"])
            test("inconsistent intermediate digest withheld",isinstance(bad,str),True)
            write("UPDATE history SET pin=? WHERE revision=2",(middle[3],))
            target=call("restore_isolated",3,snap)["isolation_ref"]
            test("restored from complete archive",call("verify_restore",3,target)["validation_ref"],target)
            write("UPDATE authority SET enabled=0 WHERE role='validator'")
            test("withdrawn validator prevents cutover",isinstance(call("restore_enable_traffic",3,target),str),True)
            write("UPDATE authority SET enabled=1 WHERE role='validator'")
            test("independent verifier reinstated",call("restore_enable_traffic",3,target)["activation_ref"],target)
    (out/"checks.json").write_bytes(encode(cases))
    print(sum(c["passed"] for c in cases),len(cases))


if __name__=="__main__":
    run(Path(sys.argv[1]))