"""Exercise an admitted two-process local controller profile, from primary loss to verified recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import ceil
import multiprocessing
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic_ns, time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "ops"),str(Path(__file__).resolve().parent)]
from assess_reference_admission import OUT, REVIEWER, content, read, ref, write
from scoped_retest import checkpoint

FOLDER = OUT / "operations-local-006"
TRIAL = "TRIAL-I-OPERATIONS"
TENANT = "local-reference-006"


def native_worker(module, path, owner_keys, cipher, port, pipe):
    sys.path.insert(0,str(module))
    from manager import Deployments, ROLES, Denied
    runtime = Deployments(path,TENANT,cipher,port)
    def invoke(req):
        who,verb,rev,tag,body = req
        start = monotonic_ns()
        try:
            result = runtime.command(owner_keys[who or ROLES[verb]],"local",verb,rev,tag,body)
            return dict(start=start,end=monotonic_ns(),status="ok",result=result,request=tag)
        except Denied as exc:
            return dict(start=start,end=monotonic_ns(),status="denied",reason=str(exc),request=tag)
    pipe.send(dict(pid=os.getpid(),path=str(path)))
    while True:
        job = pipe.recv()
        if job is None:
            return
        if isinstance(job,list):
            # Include queue delay seen by this complete submitted batch.
            def measured(req):
                result = invoke(req)
                return dict(result,submitted=submitted)
            with ThreadPoolExecutor(4) as pool:
                submitted = monotonic_ns()
                response = list(pool.map(measured,job))
        else:
            response = invoke(job)
        pipe.send(response)


def rows(path, query):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute(query).fetchall()


def exercise(module, work):
    sys.path.insert(0,str(module))
    from manager import PROFILES, ROLES, digest, encode, initialize
    profile = PROFILES["local"]
    primary = work / "primary.sqlite"
    recovery = work / "independent-standby.sqlite"
    receiver = work / "receiver.sqlite"
    initialize(primary)
    keys = {role:secrets.token_urlsafe(24) for role in set(ROLES.values())}
    with closing(sqlite3.connect(primary)) as db,db:
        db.execute("INSERT INTO live(tenant,profile) VALUES(?,'local')",(TENANT,))
        db.executemany("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",[
            (digest(token.encode()),TENANT,"local",role,role,int(time())+1800) for role,token in keys.items()])
    with closing(sqlite3.connect(receiver)) as db,db:
        db.execute("CREATE TABLE delivered(id INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            with closing(sqlite3.connect(receiver)) as db,db:
                db.execute("INSERT INTO delivered(payload) VALUES(?)",(body,))
            if json.loads(body)["label"] == "lost-after-commit":
                self.close_connection = True
            else:
                self.send_response(204)
                self.end_headers()
        def log_message(self,*args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Receiver)
    thread = Thread(target=server.serve_forever,daemon=True)
    thread.start()
    ctx = multiprocessing.get_context("spawn")
    cipher = secrets.token_bytes(32)
    children = []
    endpoints = []
    def start(path):
        end, child = ctx.Pipe()
        process = ctx.Process(target=native_worker,args=(module,path,keys,cipher,server.server_port,child))
        process.start()
        child.close()
        children.append(process)
        endpoints.append(end)
        assert end.poll(15)
        return process,end,end.recv()
    def exchange(pipe,message):
        pipe.send(message)
        if not pipe.poll(30):
            raise TimeoutError("No controller response")
        return pipe.recv()
    evidence = {}
    history = "SELECT revision,pin FROM history ORDER BY revision"
    audit = "SELECT id,verb,revision,request_key,outcome FROM audit ORDER BY id"
    try:
        primary_proc,pipe,evidence["primary"] = start(primary)
        def call(verb,rev,tag,body=None):
            result = exchange(pipe,(None,verb,rev,tag,body))
            assert result["status"] == "ok",result
            return result["result"]
        def release(rev,body):
            for verb in ("config_propose","config_validate","config_activate"):
                assert call(verb,rev,verb+str(rev),body)["candidate_sha256"] == digest(encode(body))
        release(0,dict(profile))
        send = dict(key_epoch=1,label="normal",destination="sim-local")
        assert call("fixture_send",1,"normal",send)["status"] == "sent"
        assert call("fixture_send",1,"normal",send)["status"] == "sent"
        snap = call("backup",1,"backup")
        release(1,dict(profile,application_version="2",schema_version=2,key_epoch=2))
        release(2,dict(profile,key_epoch=2,rolls_back_revision=1))
        requests = [("admin" if i%4==3 else "auditor","health",3,"load-"+str(i),None) for i in range(32)]
        evidence["load"] = exchange(pipe,requests)
        source_at = monotonic_ns()
        source_rev = rows(primary,history)
        evidence["original_audit"] = rows(primary,audit)
        with closing(sqlite3.connect(primary)) as source,closing(sqlite3.connect(recovery)) as target:
            source.backup(target)
        assert rows(recovery,history) == source_rev
        fault_start = monotonic_ns()
        primary_proc.terminate()
        primary_proc.join(10)
        assert not primary_proc.is_alive()
        stopped = monotonic_ns()
        restored_proc,pipe,evidence["standby"] = start(recovery)
        assert restored_proc.pid != primary_proc.pid
        isolated = call("restore_isolated",3,"restore",snap["encrypted_snapshot_ref"])["isolation_ref"]
        assert call("verify_restore",3,"verify",isolated)["revision"] == 3
        assert call("restore_enable_traffic",3,"enable",isolated)["activation_ref"] == isolated
        health = call("health",3,"check")
        assert health["revision"] == 3 and health["key_epoch"] == 2 and health["candidate_sha256"] == source_rev[-1][1]
        reached = monotonic_ns()
        restored_history = rows(recovery,history)
        assert restored_history == source_rev
        assert rows(recovery,audit)[:len(evidence["original_audit"])] == evidence["original_audit"]
        evidence["recovery"] = dict(source_checked=source_at,primary_termination_requested=fault_start,
            primary_terminated=stopped,standby_healthy=reached,pre_history=source_rev,post_history=restored_history,
            encrypted_snapshot=snap["encrypted_snapshot_ref"],restore=isolated,health=health,
            rto_seconds=(reached-fault_start)/1e9,rpo_lost_committed_revisions=0,
            last_matching_rev_time_age_at_fault_s=(fault_start-source_at)/1e9)
        unknown = dict(key_epoch=2,label="lost-after-commit",destination="sim-local")
        first = call("fixture_send",3,"lost",unknown)
        repeated = call("fixture_send",3,"lost",unknown)
        assert first["status"] == "unknown" and repeated == first
        received = [json.loads(v[0]) for v in rows(receiver,"SELECT payload FROM delivered ORDER BY id")]
        assert [r["label"] for r in received] == ["normal","lost-after-commit"]
        evidence["delivery"] = dict(first=first,repeated=repeated,receiver=received)
        evidence["final_audit"] = rows(recovery,audit)
        evidence["load_metrics"] = {}
        for mark in ["ok","denied"]:
            times = sorted((r["end"]-r["submitted"])/1e6 for r in evidence["load"] if r["status"]==mark)
            assert len(times) == (24 if mark=="ok" else 8)
            evidence["load_metrics"][mark] = dict(count=len(times),p95_ms=times[ceil(.95*len(times))-1])
    finally:
        for pipe in endpoints:
            try:
                pipe.send(None)
            except (BrokenPipeError,OSError):
                pass
            pipe.close()
        for child in children:
            child.join(3)
            if child.is_alive():
                child.terminate()
                child.join(3)
        server.shutdown()
        server.server_close()
        thread.join()
        for path in [primary,recovery]:
            if path.is_file():
                with closing(sqlite3.connect(path)) as db,db:
                    db.execute("UPDATE authority SET enabled=0")
    return evidence


def run():
    permit = "ENTRY-I-OPERATIONS"
    grant = read(FOLDER/(permit+".json"))["grant"]
    start = checkpoint(TRIAL,FOLDER,permit)
    directory = FOLDER/"run-001"
    directory.mkdir(exist_ok=False)
    write(directory/"start.json",start)
    begin = monotonic_ns()
    with TemporaryDirectory(prefix="of6-") as tmp:
        module = Path(tmp).resolve()
        with ZipFile(ROOT/grant["candidate"]["path"]) as z:
            inventory=json.loads(z.read("inventory.json"))
            for name in ["manager.py","profiles.json","schema.sql"]:
                key="ops/deploy/"+name
                buf=z.read(key)
                assert sha256(buf).hexdigest()==inventory[key]
                (module/name).write_bytes(buf)
        evidence = exercise(module,directory)
    evidence["wall_seconds"] = (monotonic_ns()-begin)/1e9
    evidence["native_bytes"] = sum(p.stat().st_size for p in directory.glob("*.sqlite"))
    evidence["scope"] = "The standby database and OS worker are distinct local fault domains sharing one physical Windows machine."
    raw = write(directory/"native.json",dict(producer=REVIEWER,measured=evidence,files=[ref(f) for f in sorted(directory.glob("*.sqlite"))]))
    end = checkpoint(TRIAL,FOLDER,permit)
    write(directory/"finish.json",end)
    fields = {k:grant[k] for k in ["environment","tenant","account","operation","oracle"]}
    window = write(directory/"execution-permit.json",dict(**fields,start=start,finish=end,authority=ref(FOLDER/(permit+"-authorization.json"))))
    print(write(directory/(TRIAL+".json"),dict(node=TRIAL,producer=REVIEWER,environment=grant["environment"],candidate=grant["candidate"],
        data_origin="SYNTHETIC",dataset_manifest=ref(FOLDER/"run-profile.json"),operations=grant["operation"],execution_permit=window,native=raw)))


if __name__ == "__main__":
    run()
