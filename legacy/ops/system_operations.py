"""Freeze and run a bounded synthetic controller capacity and recovery exercise."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import ceil
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from zipfile import ZipFile

import psutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence/system-revision/005/operations"
ZIP = ROOT / "evidence/reference-revision/20261130/reference-product-013/EAIEF-REF.zip"
BASE = ROOT / "baseline-revisions/CR-F2-005/manifest.json"
SCRIPT = Path(__file__).resolve()
MODES = ("local", "private", "public", "hybrid")


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def ref(path):
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": sha256(path.read_bytes()).hexdigest()}


def utc():
    return datetime.now(timezone.utc).isoformat()


def protocol():
    return dict(schema="EAIEF.CR005.OPERATIONS.v1", baseline=ref(BASE), candidate=ref(ZIP), runner=ref(SCRIPT),
                modes=list(MODES), data="synthetic role credentials, fixed profile configs, equivalent local Windows workers",
                domain="Same-host independent controller processes and durable stores; profile-specific policy is real. No off-host failover, actual provider KMS or geographic deployment.",
                load=[{"rate":400,"requests":400},{"rate":1600,"requests":400}], workers=4, denied_every=4,
                expected="All eligible requests recorded. Auditor health returns active revision 2 / epoch 2, other tested role denied. Each mode and load measured separately, from planned arrival to response.",
                recovery="Close primary normally after native backup and rotation. Copy its durable SQLite state by database backup. Start independent process, verify original encrypted snapshot plus journal, enable and read health, exercise repeat and old-key rejection.",
                effects="Primary ordinary duplicate yields one receiver entry. Standby lost reply after receiver commit keeps unknown and replay produces no second delivery. Retired key epoch denied.",
                caps={"p95_ms":500,"sustained_min_completion_rps":380,"burst_max_drain_s":0.5,
                      "rpo_max_s":900,"rto_max_s":300,"cpu_seconds_per_process":30,"peak_working_set_bytes":268435456,
                      "native_bytes_per_mode":33554432,"wall_seconds_per_mode":90,"nonloopback_connections":0,"paid_service_calls":0},
                cost_basis="Quantify controller CPU seconds, native peak working set, elapsed time, durable SQLite bytes and actual socket attempts. Paid API calls excluded by worker target allowlist; no off-host tariffs or infrastructure TCO claim.",
                missing="Region/site recovery, four physical hosted deployments, external managed KMS and billed infrastructure, sustained whole-Core workload, complete business workflow and long-wait evidence.")


def worker(phase, mode, work, output, port):
    cfg = read(OUT / "protocol.json")
    tenant = "synthetic-" + mode
    sys.path.insert(0, str(work / "package"))
    from manager import Deployments, Denied, ROLES, PROFILES, initialize, digest
    keys = read(work / "session.json")
    path = output / (phase + ".sqlite")
    sockets = []

    def local(event, args):
        if event == "socket.connect":
            endpoint = args[1]
            sockets.append(list(endpoint))
            if tuple(endpoint) != ("127.0.0.1", port):
                raise PermissionError("Scope excludes connection")
    sys.addaudithook(local)
    if phase == "primary":
        initialize(path)
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)", (tenant,mode))
            db.executemany("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",
                           [(digest(keys[role].encode()), tenant, mode, role, role, int(time.time()) + 600)
                            for role in set(ROLES.values())])
    observations = []
    with Deployments(path, tenant, bytes.fromhex(keys["snapshot_cipher"]), port) as controller:
        def call(verb, rev, tag, data=None, role=None):
            start = time.perf_counter_ns()
            try:
                value = controller.command(keys[role or ROLES[verb]], mode, verb, rev, tag, data)
                verdict = "ok"
            except Denied as exc:
                value, verdict = str(exc), "denied"
            row = dict(verb=verb, request=tag, role=role or ROLES[verb], revision=rev, start=start,
                       end=time.perf_counter_ns(), status=verdict, result=value)
            observations.append(row)
            return row

        def release(rev, config):
            for verb in ("config_propose","config_validate","config_activate"):
                assert call(verb,rev,verb+str(rev),config)["status"] == "ok"

        if phase == "primary":
            release(0,PROFILES[mode])
            normal = dict(key_epoch=1, label="normal", destination="sim-local")
            for _ in range(2):
                assert call("fixture_send",1,"ordinary",normal)["result"]["status"] == "sent"
            backup = call("backup",1,"backup")["result"]["encrypted_snapshot_ref"]
            release(1,dict(PROFILES[mode], key_epoch=2, application_version="2", schema_version=2))
            for schedule in cfg["load"]:
                rate, n = schedule["rate"], schedule["requests"]
                with ThreadPoolExecutor(cfg["workers"]) as pool:
                    futures = []
                    onset = time.perf_counter_ns()
                    for i in range(n):
                        due = onset + i * 1_000_000_000 // rate
                        wait = (due - time.perf_counter_ns()) / 1e9
                        if wait > 0:
                            time.sleep(wait)
                        tag = f"health-{rate}-{i:03}"
                        role = "admin" if (i+1) % cfg["denied_every"] == 0 else "auditor"
                        submitted = time.perf_counter_ns()
                        futures.append((due, submitted, pool.submit(call,"health",2,tag,None,role)))
                    for due, submitted, future in futures:
                        future.result().update(planned=due, submitted=submitted)
        else:
            backup = read(output/"primary.json")["backup"]
            target = call("restore_isolated",2,"restore",backup)["result"]["isolation_ref"]
            assert call("verify_restore",2,"verify",target)["result"]["revision"] == 2
            assert call("restore_enable_traffic",2,"enable",target)["result"]["activation_ref"] == target
            recovered = call("health",2,"recovered")
            assert recovered["result"]["revision"] == recovered["result"]["key_epoch"] == 2
            for _ in range(2):
                assert call("fixture_send",2,"ack-absent",dict(key_epoch=2,label="ack-absent",destination="sim-local"))["result"]["status"] == "unknown"
            assert call("fixture_send",2,"retired",dict(key_epoch=1,label="retired",destination="sim-local"))["status"] == "denied"
    proc = psutil.Process()
    cpu = proc.cpu_times()
    save(output/(phase+".json"),dict(mode=mode,phase=phase,process_id=os.getpid(),observations=observations,
            backup=backup,connection_attempts=sockets,cpu_user_seconds=cpu.user,cpu_system_seconds=cpu.system,
            peak_working_set_bytes=proc.memory_info().peak_wset,completed_utc=utc()))


def measure(output, mode, work, port):
    output.mkdir()
    started = time.perf_counter_ns()
    def run(phase):
        subprocess.run([sys.executable,"-I","-B",str(SCRIPT),"worker",phase,mode,str(work),str(output),str(port)],
                       check=True, timeout=90)
    run("primary")
    primary_exit = time.perf_counter_ns()
    with closing(sqlite3.connect((output/"primary.sqlite").as_uri()+"?mode=ro",uri=True)) as source, closing(sqlite3.connect(output/"standby.sqlite")) as target:
        checkpoint = time.perf_counter_ns()
        source.backup(target)
    run("standby")
    finished = time.perf_counter_ns()
    native_bytes = sum(p.stat().st_size for p in output.glob("*.sqlite"))
    timing = dict(started=started,primary_exit_observed=primary_exit,checkpoint=checkpoint,finished=finished,
                  native_bytes=native_bytes,reference_monotonic_clock=time.get_clock_info("perf_counter").implementation)
    save(output/"timing.json",timing)
    primary, standby = (read(output/(phase+".json")) for phase in ("primary","standby"))
    restored = next(r for r in standby["observations"] if r["request"]=="recovered")
    cap = read(OUT/"protocol.json")["caps"]
    row = dict(mode=mode,load={},rto_seconds=(restored["end"]-primary_exit)/1e9,
               wall_seconds=(finished-started)/1e9,native_bytes=native_bytes,
               worker_cpu_seconds=[r["cpu_user_seconds"]+r["cpu_system_seconds"] for r in (primary,standby)],
               worker_peak_bytes=[r["peak_working_set_bytes"] for r in (primary,standby)])
    for schedule in read(OUT/"protocol.json")["load"]:
        rate = schedule["rate"]
        observed = [o for o in primary["observations"] if o["request"].startswith(f"health-{rate}-")]
        elapsed = (max(o["end"] for o in observed)-min(o["planned"] for o in observed))/1e9
        latencies = sorted((o["end"]-o["planned"])/1e6 for o in observed)
        row["load"][str(rate)] = dict(requests=len(observed),p95_ms=latencies[ceil(.95*len(latencies))-1],
                                     completions_per_second=len(observed)/elapsed,
                                     burst_drain_seconds=max(0,elapsed-len(observed)/rate))
    row["producer_capacity_result"] = all(x["p95_ms"]<=cap["p95_ms"] for x in row["load"].values()) and (
        row["load"]["400"]["completions_per_second"]>=cap["sustained_min_completion_rps"] and
        row["load"]["1600"]["burst_drain_seconds"]<=cap["burst_max_drain_s"])
    return row


def execute():
    assert read(OUT/"protocol.json")==protocol()
    run = OUT / ("run-%03d" % (max((int(p.name[4:]) for p in OUT.glob("run-[0-9][0-9][0-9]")),default=0)+1))
    run.mkdir()
    save(run/"opened.json",dict(at=utc(),protocol=ref(OUT/"protocol.json"),candidate=ref(ZIP),baseline=ref(BASE)))
    receipts = []
    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            receipts.append(dict(body=body, received=time.perf_counter_ns()))
            if body["label"] == "ack-absent":
                self.close_connection=True
            else:
                self.send_response(204)
                self.end_headers()
        def log_message(self,*args):
            pass
    with TemporaryDirectory(prefix="eaief-005-ops-") as temp, ThreadingHTTPServer(("127.0.0.1",0),Receiver) as receiver:
        work=Path(temp)
        package=work/"package"
        package.mkdir()
        with ZipFile(ZIP) as archive:
            inventory=json.loads(archive.read("inventory.json"))
            for name in ("manager.py","profiles.json","schema.sql"):
                member="ops/deploy/"+name
                raw=archive.read(member)
                assert sha256(raw).hexdigest()==inventory[member]
                (package/name).write_bytes(raw)
        sys.path.insert(0,str(package))
        from manager import ROLES
        keys={role:secrets.token_urlsafe(32) for role in set(ROLES.values())}
        save(work/"session.json", dict(keys,snapshot_cipher=secrets.token_hex(32)))
        service=Thread(target=receiver.serve_forever,daemon=True)
        service.start()
        summary=[]
        try:
            for mode in MODES:
                summary.append(measure(run/mode,mode,work,receiver.server_port))
        finally:
            receiver.shutdown()
            service.join()
            save(run/"receiver.json",receipts)
    save(run/"closed.json",dict(at=utc(),opened=ref(run/"opened.json"),results=summary,
                                artifacts=[ref(p) for p in sorted(run.rglob("*")) if p.is_file()]))
    print(run)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["freeze","run","worker"])
    parser.add_argument("worker_args",nargs="*")
    args=parser.parse_args()
    if args.action=="freeze":
        OUT.mkdir(parents=True,exist_ok=True)
        path=OUT/"protocol.json"
        if not path.exists():save(path,protocol())
        assert read(path)==protocol()
        print(ref(path))
    elif args.action=="run":
        execute()
    else:
        phase,mode,work,dest,port=args.worker_args
        worker(phase,mode,Path(work),Path(dest),int(port))
