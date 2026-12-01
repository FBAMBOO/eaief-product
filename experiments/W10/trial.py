"""Run signed simulations, add durable fixtures and retain actual independent store reads."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf8")


def acknowledge(root):
    authority = root / "authority.sqlite"
    receipt = root / "replica.sqlite"
    backup = root / "stale.sqlite"
    with closing(sqlite3.connect(authority)) as source, source:
        source.executescript("""
        CREATE TABLE status(tenant, doc, rev, epoch, live, PRIMARY KEY(tenant,doc,rev));
        CREATE TABLE receipt(tenant, doc, rev, epoch, port, PRIMARY KEY(tenant,doc,rev,port));
        """)
        source.executemany("INSERT INTO status VALUES(?,1,2,7,1)", [("A",),("B",)])
    with closing(sqlite3.connect(receipt)) as dest, dest:
        dest.execute("CREATE TABLE cache(tenant, doc, rev, port, body, PRIMARY KEY(tenant,doc,rev,port))")
        dest.executemany("INSERT INTO cache VALUES(?,1,2,?,?)",
                         [(t,p,t+" governed") for t in ("A","B") for p in range(8)])
        dest.commit()
        with closing(sqlite3.connect(backup)) as snap:
            dest.backup(snap)
    with closing(sqlite3.connect(authority)) as source, source:
        source.execute("UPDATE status SET epoch=8,live=0 WHERE tenant='A' AND doc=1 AND rev=2")
    rows = []
    def expect(case, actual, expected):
        rows.append(dict(case=case,actual=actual,expected=expected))
        if actual != expected:
            raise AssertionError(case)
    def read(t, port, path):
        with closing(sqlite3.connect(authority)) as source, closing(sqlite3.connect(path)) as dest:
            current = source.execute("SELECT live FROM status WHERE tenant=? AND doc=1 AND rev=2",(t,)).fetchone()
            if current != (1,):
                return None
            result = dest.execute("SELECT body FROM cache WHERE tenant=? AND doc=1 AND rev=2 AND port=?",(t,port)).fetchone()
            return result[0] if result else None
    def clear(t, epoch, port):
        with closing(sqlite3.connect(authority)) as source, source:
            source.execute("BEGIN IMMEDIATE")
            if type(epoch) is not int or type(port) is not int or not 0 <= port < 8:
                return False
            if source.execute("SELECT epoch,live FROM status WHERE tenant=? AND doc=1 AND rev=2",(t,)).fetchone() != (epoch,0):
                return False
            with closing(sqlite3.connect(receipt)) as dest, dest:
                dest.execute("DELETE FROM cache WHERE tenant=? AND doc=1 AND rev=2 AND port=?",(t,port))
            with closing(sqlite3.connect(receipt)) as witness:
                if witness.execute("SELECT 1 FROM cache WHERE tenant=? AND doc=1 AND rev=2 AND port=?",(t,port)).fetchone():
                    return False
            source.execute("INSERT OR IGNORE INTO receipt VALUES(?,1,2,?,?)",(t,epoch,port))
            return True
    def observed_count(db, query):
        with closing(sqlite3.connect(db)) as conn:
            return conn.execute(query).fetchone()[0]
    for port in range(8):
        expect(f"postcommit/{port}", read("A",port,receipt),None)
        expect(f"backup reader/{port}", read("A",port,backup),None)
        expect(f"other tenant/{port}", read("B",port,receipt),"B governed")
        expect(f"late acknowledgement/{port}",clear("A",7,port),False)
        if port < 7:
            expect(f"confirmed cleanup/{port}",clear("A",8,port),True)
    expect("one missing remains",observed_count(receipt,"SELECT count(*) FROM cache WHERE tenant='A'"),1)
    expect("seven independent cleanup receipts",observed_count(authority,"SELECT count(*) FROM receipt"),7)
    expect("unavailable recipient recovered",clear("A",8,7),True)
    expect("duplicate cleanup",clear("A",8,7),True)
    expect("reject unknown port",clear("A",8,8),False)
    expect("reject ambiguous port",clear("A",8,True),False)
    expect("old snapshot physically present",observed_count(backup,"SELECT count(*) FROM cache WHERE tenant='A'"),8)
    expect("separate tenant preserved",observed_count(receipt,"SELECT count(*) FROM cache WHERE tenant='B'"),8)
    expect("all eight acknowledged",observed_count(authority,"SELECT count(*) FROM receipt"),8)
    return rows


def main(node, inputs, pg, out):
    root = Path(__file__).resolve().parents[2]
    out.mkdir(parents=True,exist_ok=False)
    card = next(row for row in json.loads((root/".runtime/verified/plan/dispatch/dag.json").read_bytes())["nodes"]
                if row["id"]==node)
    frozen_files = dict.fromkeys(card["detail"]["inputs"])
    if node == "X-SCOPE-W10-T01":
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from knowledge import lifecycle
        cwd = inputs/"F11/f1/knowledge"
        replay = subprocess.run([sys.executable,"-B","-m","unittest","discover","-v","-s",str(cwd)],cwd=cwd,capture_output=True)
        (out/"signed-replay.txt").write_bytes(replay.stdout+replay.stderr)
        replay.check_returncode()
        rows = lifecycle(inputs,out)
        frozen_files.update(dict.fromkeys(("F11/f1/knowledge/guard.py","F11/f1/knowledge/test_knowledge.py")))
        tested = "Synthetic command lifecycle with four independent named fixture roles, version-bound source attestations, persistent serialized command history and fresh reader reconstruction."
    elif node == "X-SCOPE-W10-T02":
        sys.path.insert(0,str(inputs/"E1/labs/service/code"))
        from pg_local import isolated_pg
        sys.modules.pop("common",None)
        sys.path.insert(0,str(inputs/"E1/labs/information"))
        import knowledge_lab
        os.environ["PATH"] = str(pg)+os.pathsep+os.environ["PATH"]
        with isolated_pg(pg) as connect:
            knowledge_lab.run(connect,out)
            with connect() as witness:
                db_counts={table:witness.execute("SELECT count(*) FROM "+table).fetchone()[0]
                           for table in ("kdoc","pub","tomb","dependency","kcache")}
            dump(out/"postgres-readback.json",db_counts)
            # 64 promotion cases plus 6 candidates for the separate 64-task reuse panel.
            assert db_counts == {"kdoc":70,"pub":63,"tomb":60,"dependency":480,"kcache":480}
        script = inputs/"E3/governance/retention_r1.py"
        subprocess.run([sys.executable,"-B",str(script),str(out/"retention.json")],check=True)
        rows = acknowledge(out)
        frozen_files.update(dict.fromkeys(("E1/labs/service/code/pg_local.py","E1/labs/service/code/common.py",
                            "E1/labs/information/knowledge_lab.py","E1/labs/information/common.py","E3/governance/retention_r1.py")))
        tested = "Local PostgreSQL race, cache and old-snapshot replay under two strategies, local SQLite eight-way cleanup, receipts and legal-custody fixture."
    else:
        raise ValueError(node)
    dump(out/"observations.json",rows)
    dump(out/"manifest.json", dict(node_id=node,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
         scope="Local F0 technical candidate",tested=tested,operation=card["detail"]["operation"],
         frozen={k:sha(inputs/k) for k in frozen_files},checks=len(rows),
         implementations={p.relative_to(root).as_posix():sha(p) for p in sorted((root/"experiments/W10").glob("*.py"))},
         files={p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob("*")) if p.is_file()},
         remaining="Synthetic identities and source proofs, no independent enterprise identity, custody authority, distributed storage availability or site SLA.",
         alternative="Fresh source reads, synchronous transactional invalidation and asynchronous epoch fencing were compared in the local control.",
         fallback="Withhold publication or new use when the authority, evidence or version is unresolved. Discard the local fixture.",
         resources="CPython, SQLite and local PostgreSQL. No remote account, subscription or external data."))


if __name__ == "__main__":
    main(sys.argv[1],*(Path(value).resolve() for value in sys.argv[2:]))
