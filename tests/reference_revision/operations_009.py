"""Use the managed controller serving lifetime for the identical local 32-request failover trial."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
from time import monotonic_ns, perf_counter_ns

sys.path.insert(0,str(Path(__file__).resolve().parent))
import operations_failover as prior


def managed_worker(module,path,keys,cipher,port,pipe):
    sys.path.insert(0,str(module))
    from manager import Deployments, ROLES, Denied
    with closing(sqlite3.connect(path)) as provision:
        assert provision.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal"
        assert provision.execute("PRAGMA synchronous").fetchone()[0]==2
    with Deployments(path,prior.TENANT,cipher,port) as controller:
        native = controller._session_connection
        settings = [native.execute("PRAGMA "+k).fetchone()[0] for k in ("journal_mode","synchronous")]
        assert settings==["wal",2]
        pipe.send(dict(pid=os.getpid(),path=str(path),journal_mode=settings[0],synchronous=settings[1],managed_service=True))
        def invoke(req):
            role,verb,revision,tag,body=req
            started=monotonic_ns()
            high_start=perf_counter_ns()
            try:
                result=controller.command(keys[role or ROLES[verb]],"local",verb,revision,tag,body)
                return dict(start=started,end=monotonic_ns(),high_start=high_start,high_end=perf_counter_ns(),
                            status="ok",result=result,request=tag)
            except Denied as exc:
                return dict(start=started,end=monotonic_ns(),high_start=high_start,high_end=perf_counter_ns(),
                            status="denied",reason=str(exc),request=tag)
        while True:
            job=pipe.recv()
            if job is None:
                break
            if isinstance(job,list):
                def measured(req):
                    return dict(invoke(req),submitted=submitted,high_submitted=high_submitted)
                with ThreadPoolExecutor(4) as pool:
                    submitted=monotonic_ns()
                    high_submitted=perf_counter_ns()
                    result=list(pool.map(measured,job))
            else:
                result=invoke(job)
            pipe.send(result)


if __name__=="__main__":
    prior.FOLDER=prior.OUT/"operations-managed-session-009"
    prior.native_worker=managed_worker
    prior.run()
