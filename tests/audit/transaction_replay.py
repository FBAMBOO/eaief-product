"""Run the local product audit port against separate PostgreSQL and receiver storage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys

import psycopg
from psycopg import sql
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "src"))
from eaief.audit import AuditPort


class Receiver:
    def __init__(self, file, key, fault=""):
        self.file, self.key, self.fault = file, key, fault

    def lookup(self, tenant, event_id):
        if self.fault == "unobservable":
            raise OSError("Synthetic independent receiver unavailable")
        if self.fault == "forged":
            return b"0" * 64
        if self.fault == "before-put":
            os._exit(31)
        with sqlite3.connect(self.file) as witness:
            row = witness.execute("SELECT signature FROM receipts WHERE tenant=? AND id=?", (tenant,event_id)).fetchone()
        return row[0] if row else None

    def put(self, row):
        if self.fault == "empty-ack":
            return
        sig = self.key.sign(rfc8785.dumps(row))
        with sqlite3.connect(self.file) as receiver:
            receiver.execute("INSERT OR IGNORE INTO receipts VALUES(?,?,?,?)",
                             (row["tenant"],row["event_id"],row["digest"],sig))
        if self.fault == "after-put":
            os._exit(32)


def launch():
    settings = json.load(sys.stdin)
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(settings["key"]))
    receiver = Receiver(settings["file"],key,settings["fault"])
    port = AuditPort(*settings["pg"],receiver=receiver,receipt_key=key.public_key())
    if settings["fault"] in {"before-record","after-record"}:
        if settings["fault"] == "after-record":
            port.record(settings["id"],"sim-source",{"marker":settings["id"]})
        os._exit(30)
    port.deliver(settings["id"])
    os._exit(33)


if sys.argv[1] == "--child":
    launch()

inputs, pg, out = [Path(v).resolve() for v in sys.argv[1:]]
sys.path.insert(0,str(inputs / "E1/labs/service/code"))
from pg_local import isolated_pg

os.environ["PATH"] = str(pg) + os.pathsep + os.environ["PATH"]
out.mkdir(parents=True, exist_ok=False)
file = out / "independent-receiver.sqlite"
with sqlite3.connect(file) as state:
    state.execute("CREATE TABLE receipts(tenant text,id text,digest text,signature blob,primary key(tenant,id))")
key = Ed25519PrivateKey.generate()
checks = []


def observe(label, expected, actual):
    checks.append(dict(case=label, expected=expected, actual=actual, passed=expected == actual))
    assert expected == actual, label


with isolated_pg(pg) as connect, connect() as admin:
    admin.execute((root / "src/eaief/storage/001_tenant_revision.sql").read_text("utf8"))
    admin.execute((root / "src/eaief/audit/001_transactional_events.sql").read_text("utf8"))
    credentials = {}
    for role, group in [("sim_a","eaief_store_client"),("sim_b","eaief_store_client"),("local_dispatch","eaief_audit_dispatch")]:
        passwd = secrets.token_urlsafe(24)
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}").format(
            sql.Identifier(role),sql.Literal(passwd),sql.Identifier(group)))
        credentials[role] = [admin.info.port,"postgres",role,passwd]
    admin.execute("INSERT INTO eaief_store.tenant_source VALUES ('sim_a','sim-source',true),('sim_b','sim-source',true)")
    admin.execute("INSERT INTO eaief_audit.worker_tenant VALUES ('local_dispatch','sim_a')")
    source = AuditPort(*credentials["sim_a"])
    def worker(fault=""):
        return AuditPort(*credentials["local_dispatch"],receiver=Receiver(file,key,fault),receipt_key=key.public_key())
    def crash(label, fault):
        role = "sim_a" if fault.endswith("record") else "local_dispatch"
        child = subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--child"], input=json.dumps(dict(
            pg=credentials[role], file=str(file), key=key.private_bytes_raw().hex(), fault=fault,id=label)).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        observe(label+" "+fault, {"before-record":30,"after-record":30,"before-put":31,"after-put":32,"after-ack":33}[fault],
                child.returncode)
    def counts(event):
        with connect() as w:
            return w.execute("SELECT (SELECT count(*) FROM eaief_audit.marker WHERE event_id=%s), "
                             "(SELECT count(*) FROM eaief_audit.outbox WHERE event_id=%s)",(event,event)).fetchone()

    crash("first","before-record")
    observe("precommit death leaves no marker or intent",(0,0),counts("first"))
    crash("first","after-record")
    observe("postcommit death retains both",(1,1),counts("first"))
    crash("first","before-put")
    observe("source remains unknown","unknown",admin.execute("SELECT state FROM eaief_audit.outbox WHERE event_id='first'").fetchone()[0])
    crash("first","after-put")
    with sqlite3.connect(file) as witness:
        observe("receipt exists independently after process loss",1,witness.execute("SELECT count(*) FROM receipts WHERE id='first'").fetchone()[0])
    crash("first","after-ack")
    observe("terminal replay","acknowledged",worker("unobservable").deliver("first"))
    admin.execute("ALTER TABLE eaief_audit.marker DISABLE TRIGGER enqueue_marker")
    try: source.record("audit-disabled","sim-source",{})
    except RuntimeError: pass
    observe("audit disabled rejects whole commit",(0,0),counts("audit-disabled"))
    admin.execute("ALTER TABLE eaief_audit.marker ENABLE TRIGGER enqueue_marker")
    admin.execute("ALTER TABLE eaief_audit.outbox RENAME TO under_repair")
    try: source.record("audit-unavailable","sim-source",{})
    except psycopg.Error: pass
    admin.execute("ALTER TABLE eaief_audit.under_repair RENAME TO outbox")
    observe("audit write fails closed",(0,0),counts("audit-unavailable"))
    source.record("other","sim-source",{"marker":2})
    source.record("other","sim-source",{"marker":2})
    try: source.record("other","sim-source",{"marker":42})
    except ValueError: pass
    else: raise AssertionError("conflicting event ID accepted")
    for fault in ["unobservable","forged","empty-ack"]:
        observe("pending "+fault,"unknown",worker(fault).deliver("other"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        observe("replayed concurrent deliveries",["acknowledged"]*8,list(pool.map(lambda _:worker().deliver("other"),range(8))))
    try:
        admin.execute("UPDATE eaief_audit.outbox SET state='unknown', receipt_signature=null WHERE event_id='first'")
    except psycopg.Error: pass
    else: raise AssertionError("terminal transition accepted")
    AuditPort(*credentials["sim_b"]).record("foreign","sim-source",{})
    try: worker().deliver("foreign")
    except KeyError: pass
    else: raise AssertionError("foreign tenant outbox was delivered")
    with connect() as witness, sqlite3.connect(file) as sink:
        rows = witness.execute("SELECT m.tenant,m.event_id,m.digest,o.event_digest,o.state "
                               "FROM eaief_audit.marker m JOIN eaief_audit.outbox o USING(tenant,event_id) ORDER BY 1,2").fetchall()
        stored = sink.execute("SELECT tenant,id,digest,signature FROM receipts ORDER BY 1,2").fetchall()
        observe("source/destination logical counts",(3,2),(len(rows),len(stored)))
        observe("marker/intent digest equality",True,all(m==o for _,_,m,o,_ in rows))
        for tenant, event, digest, signature in stored:
            key.public_key().verify(signature,rfc8785.dumps({"tenant":tenant,"event_id":event,"digest":digest}))
            observe("matched independent receipt "+event,True,(tenant,event,digest,digest,"acknowledged") in rows)
        observe("undelivered row stays pending","pending",rows[-1][-1])
        (out/"source-readback.json").write_text(json.dumps(rows,indent=2),encoding="utf8")
    mismatched = AuditPort(*credentials["local_dispatch"],receiver=Receiver(file,key),
                           receipt_key=Ed25519PrivateKey.generate().public_key())
    observe("stored acknowledgment against another public key","unknown",mismatched.deliver("first"))
    observe("stored acknowledgment against configured receiver key","acknowledged",worker().deliver("first"))
    for name, stored_text in (("malformed","not-hex"),("copied",stored[0][3].hex())):
        source.record(name,"sim-source",{"case":name})
        admin.execute("UPDATE eaief_audit.outbox SET state='acknowledged',receipt_signature=%s WHERE event_id=%s",(stored_text,name))
        observe("restored signature "+name, "unknown",worker().deliver(name))
        with sqlite3.connect(file) as witness:
            observe("no second dispatch "+name,0,witness.execute("SELECT count(*) FROM receipts WHERE id=?",(name,)).fetchone()[0])

observations = b"".join((json.dumps(c)+"\n").encode() for c in checks)
(out/"checks.jsonl").write_bytes(observations)
files=[root/"src/eaief/audit/001_transactional_events.sql",root/"src/eaief/audit/__init__.py",
       Path(__file__).resolve(),root/"src/eaief/storage/001_tenant_revision.sql"]
manifest=dict(node="W03-T04",producer="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
              scope="Local PG16.16 approved tenant marker and durable security intent; deduplicated local destination with immutable Ed25519 receipts",
              artifacts={f.relative_to(root).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
              raw={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in out.iterdir()},
              public_receipt_key=key.public_key().public_bytes_raw().hex(),checks=len(checks),failures=0,
              limits="Synthetic local receiver only; no third-party delivery or business release authority.")
(out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
print(json.dumps({"checks":len(checks),"failures":0}))
