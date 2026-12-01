"""Check concurrent health decisions and failed-commit visibility on the sealed package."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations as trial


def check():
    location=trial.OUT/"015"
    archive=location/"candidate/EAIEF-REF.zip"
    results={}
    with TemporaryDirectory(prefix="eaief-op-check-") as tmp:
        root=Path(tmp)
        with ZipFile(archive) as z:
            for name in ("manager.py","schema.sql","profiles.json"):
                (root/name).write_bytes(z.read("ops/deploy/"+name))
        sys.path.insert(0,str(root))
        from manager import Deployments, Denied, initialize, digest
        database=root/"native.sqlite"
        initialize(database)
        tenant="synthetic-batch"
        key=secrets.token_urlsafe(32)
        admin=secrets.token_urlsafe(32)
        cipher=secrets.token_bytes(32)
        with closing(sqlite3.connect(database)) as db,db:
            db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)",(tenant,"local"))
            for role,secret in (("auditor",key),("admin",admin)):
                db.execute("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",(digest(secret.encode()),tenant,"local",role,role,int(time.time())+500))
        with Deployments(database,tenant,cipher) as api:
            conn=api._session_connection
            def batch(group):
                barrier=Barrier(4)
                def command(request):
                    tag,token,prior=request
                    barrier.wait(timeout=10)
                    try:
                        result=api.command(token,"local","health",prior,tag)
                        return tag,result["revision"]
                    except (Denied,sqlite3.DatabaseError) as exc:
                        return tag,[type(exc).__name__,str(exc)]
                with ThreadPoolExecutor(4) as pool:
                    return dict(pool.map(command,group))
            requests=[("valid-1",key,0),("wrong-role",admin,0),("stale",key,2),("valid-2",key,0)]
            decisions=batch(requests)
            assert decisions=={"valid-1":0,"wrong-role":["Denied","DENIED_OR_NOT_FOUND"],"stale":["Denied","STALE_REVISION"],"valid-2":0}
            def raw():
                with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                    return db.execute("SELECT request_key,outcome FROM audit ORDER BY id").fetchall()
            audits=raw()
            assert dict(audits)=={"valid-1":"OK","valid-2":"OK","wrong-role":"DENIED_OR_NOT_FOUND","stale":"STALE_REVISION"}
            # Cause the native COMMIT itself to fail. Every waiter must see failure
            # and an independent connection must observe the exact prior audit.
            conn.set_authorizer(lambda action,a,*rest: sqlite3.SQLITE_DENY if
                                action==sqlite3.SQLITE_TRANSACTION and a=="COMMIT" else sqlite3.SQLITE_OK)
            failed=batch([("fault-"+str(i),key,0) for i in range(4)])
            conn.set_authorizer(None)
            assert all(isinstance(val,list) and val[0]=="DatabaseError" for val in failed.values()) and raw()==audits
            with closing(sqlite3.connect(database)) as db,db:
                db.execute("UPDATE authority SET enabled=0 WHERE role='auditor'")
            revoked=batch([("revoked-"+str(i),key,0) for i in range(4)])
            assert set(tuple(value) for value in revoked.values())=={("Denied","DENIED_OR_NOT_FOUND")}
            assert all(outcome=="DENIED_OR_NOT_FOUND" for tag,outcome in raw() if tag.startswith("revoked-"))
            results=dict(mixed_batch=decisions,failed_commit=failed,after_revocation=revoked,final_native_audit=raw())
        assert sum(1 for s,_ in results["final_native_audit"] if s.startswith("revoked-"))==4
        assert sha256((root/"manager.py").read_bytes()).hexdigest()==trial.ref(trial.ROOT/"ops/deploy/manager.py")["sha256"]
    out=location/"batch-atomicity.json"
    trial.save(out,dict(at=datetime.now(timezone.utc).isoformat(),candidate=trial.ref(archive),runner=trial.ref(Path(__file__).resolve()),results=results))
    print(trial.ref(out))


if __name__=="__main__":
    check()
