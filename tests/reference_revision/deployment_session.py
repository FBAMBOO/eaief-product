"""Verify serving-connection lifetime, fresh authority, multi-process writes and ordinary recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import multiprocessing
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"ops/deploy"),str(ROOT/"ops")]
from manager import Deployments, Denied, digest, initialize
from assess_reference_admission import OUT, ref, write


def outside(path, token, key, pipe):
    controller=Deployments(path,"sample",key)
    with controller:
        pipe.send("open")
        pipe.recv()
        for i in range(12):
            controller.command(token,"local","health",0,"second-"+str(i))
        pipe.send("load complete")
        pipe.recv()
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("UPDATE authority SET enabled=0 WHERE actor='primary'")
    pipe.send("revoked")


def run():
    case=OUT/"operations-managed-session-009"
    case.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="es9-") as scratch:
        path=Path(scratch).resolve()/"controller.sqlite"
        initialize(path)
        keys={name:secrets.token_hex(32) for name in ["primary","other"]}
        cipher=secrets.token_bytes(32)
        with closing(sqlite3.connect(path)) as db,db:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal"
            db.execute("INSERT INTO live(tenant,profile) VALUES('sample','local')")
            for name,token in keys.items():
                db.execute("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",(digest(token.encode()),"sample","local","auditor",name,int(time())+300))
        controller=Deployments(path,"sample",cipher)
        proc_ctx=multiprocessing.get_context("spawn")
        left,right=proc_ctx.Pipe()
        proc=proc_ctx.Process(target=outside,args=(path,keys["other"],cipher,right))
        proc.start()
        right.close()
        try:
            assert left.poll(15) and left.recv()=="open"
            with controller:
                left.send("begin")
                with ThreadPoolExecutor(4) as pool:
                    work=list(pool.map(lambda i:controller.command(keys["primary"],"local","health",0,"first-"+str(i)),range(12)))
                assert all(v["revision"]==0 for v in work)
                assert left.poll(15) and left.recv()=="load complete"
                left.send("withdraw")
                assert left.poll(15) and left.recv()=="revoked"
                try:
                    controller.command(keys["primary"],"local","health",0,"revoked")
                except Denied:
                    pass
                else:
                    raise AssertionError("Runtime ignored independently committed withdrawal")
                try:
                    with controller:
                        pass
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("Nested serving context accepted")
                handle=controller._session_connection
                raise InterruptedError("ordinary shutdown test")
        except InterruptedError:
            pass
        finally:
            proc.join(10)
            if proc.is_alive():
                proc.terminate()
                proc.join()
            left.close()
        assert proc.exitcode==0 and controller._session_connection is None
        try:
            handle.execute("SELECT 1")
        except sqlite3.ProgrammingError:
            pass
        else:
            raise AssertionError("Connection survived context exit")
        moved=path.with_name("reopened.sqlite")
        path.rename(moved)
        restored=Deployments(moved,"sample",cipher)
        assert restored.command(keys["other"],"local","health",0,"nonresident")["revision"]==0
        with restored:
            assert restored.command(keys["other"],"local","health",0,"reopened")["revision"]==0
        with closing(sqlite3.connect(moved)) as db:
            journal=db.execute("SELECT request_key,outcome FROM audit ORDER BY id").fetchall()
        assert sum(out=="OK" for _,out in journal)==26 and len(journal)==27 and len(set(k for k,_ in journal))==27
    print(write(case/"ordinary-regression.json",dict(component=ref(ROOT/"ops/deploy/manager.py"),
        driver=ref(Path(__file__).resolve()),concurrent_native=journal,two_processes=True,primary_threads=4,
        authority_revoked_from_other_process=True,nested_rejected=True,exception_closed_real_sqlite_handle=True,
        native_file_renamed_and_reopened=True,default_and_resident_readback=0)))


if __name__=="__main__":
    run()
