"""Exercise a separately seeded two-namespace registry and inspect its authoritative rows."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"src"))
from eaief.registry import TypeRegistry, initialize


def run(contracts, output):
    results=[]
    def observe(name, operation, expected):
        try:
            actual=operation()
        except ValueError as exc:
            actual=str(exc)
        results.append(dict(case=name, expected=expected, actual=actual, passed=actual==expected))
    with tempfile.TemporaryDirectory() as directory:
        database=Path(directory)/"qa.sqlite"
        initialize(database)
        live=int(time.time())+1200
        actor="qa-reviewer"
        ref=dict(tenant="QA",kind="source",id="same",revision=1)
        with closing(sqlite3.connect(database)) as observer:
            credential=sha256(b"qa-token").hexdigest()
            observer.execute("INSERT INTO session_binding VALUES (?,?,?,?,?,?)",(credential,"QA",actor,"steward","SIM",live))
            for tenant in ("QA","OTHER"):
                for revision in (1,2):
                    key=(tenant,"source","same",revision)
                    row=dict(ref,tenant=tenant,revision=revision)
                    observer.execute("INSERT INTO ref_record VALUES (?,?,?,?,?,0)",(*key,json.dumps(row).encode()))
                    observer.execute("INSERT INTO ref_reader VALUES (?,?,?,?,?,?)",(tenant,actor,"source","same",revision,live))
            observer.commit()
            port=TypeRegistry(contracts,database,"qa-token")
            observe("current-key",lambda:port.resolve(ref),ref)
            observe("same-id-other-namespace",lambda:port.resolve(dict(ref,tenant="OTHER")),"REFERENCE_HIDDEN")
            for value in ("false","true",0,1,None):
                observe("invalid-direction-"+repr(value),lambda:port.migrate("same",1,"irrelevant",undo=value),"INVALID_DIRECTION")
            observer.execute("UPDATE ref_reader SET expires=0 WHERE tenant='QA' AND revision=1")
            observer.commit()
            observe("expired-only-at-r1",lambda:port.resolve(ref),"REFERENCE_HIDDEN")
            other=dict(ref,revision=2)
            observe("r2-unaffected",lambda:port.resolve(other),other)
            observer.execute("UPDATE session_binding SET expires=0")
            observer.commit()
            observe("session-rechecked",lambda:port.resolve(other),"UNAUTHENTICATED")
            observe("no-migration-effect",lambda:observer.execute("SELECT COUNT(*) FROM migration_event").fetchone()[0],0)
    output.write_text(json.dumps(results,indent=2),encoding="utf8")
    if not all(r["passed"] for r in results):
        raise AssertionError([r["case"] for r in results if not r["passed"]])
    print(len(results))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
