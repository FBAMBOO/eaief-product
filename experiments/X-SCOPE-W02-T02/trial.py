"""Drive authenticated fixture submissions and recheck each effect from a separate connection."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from time import perf_counter_ns
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

lab = Path(__file__).resolve().parent
sys.path.insert(0, str(lab))
from gate import digest, execute, preflight

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=False)
db = out / "synthetic-source.sqlite"
keys = {name: Ed25519PrivateKey.generate() for name in ("requester", "approver", "executor")}
public = {name: key.public_key() for name, key in keys.items()}
ctrl = sqlite3.connect(db, isolation_level=None)
ctrl.executescript("""
    CREATE TABLE policy(tenant text,endpoint text,epoch integer,rev integer,enabled integer,primary key(tenant,endpoint));
    INSERT INTO policy VALUES('sim-a','source-A',3,7,1);
    CREATE TABLE effect(op text primary key,digest text not null,approval text not null);
    CREATE TABLE audit(op text,digest text,disposition text);
""")
checks = []


def signed(key, obj):
    return keys[key].sign(rfc8785.dumps(obj))


def trial(label, expected, *, amendment=None, grant_change=None, wrong=None, now=10):
    body = dict(operation=label, tenant="sim-a", subject="requester", target="source-A", environment="isolated-sim",
                revision=7, epoch=3, purpose="bounded-test", effect="append-marker", params={"quantity": 1})
    approval = {"request": digest(body), "expires": 20, "from": 5, "signer": "approver",
                "subject": "requester", "delegate": "executor", "max_quantity": 2}
    if grant_change:
        approval.update(grant_change)
    if amendment:
        body.update(amendment)
    sigs = [signed("requester", body), signed("approver", approval),
            signed("executor", {"approval": digest(approval), "request": digest(body)})]
    if wrong is not None:
        sigs[wrong] = b"x" * 64
    pre_start = perf_counter_ns()
    envelope_only = preflight(public, body, sigs[0], approval, sigs[1], sigs[2], now)
    pre_ns = perf_counter_ns() - pre_start
    start = perf_counter_ns()
    observed = execute(db, public, body, sigs[0], approval, sigs[1], sigs[2], now=now)
    with sqlite3.connect(db) as witness:
        effects = witness.execute("SELECT op,digest,approval FROM effect WHERE op=?", (label,)).fetchall()
        available = witness.execute("SELECT 1 FROM sqlite_master WHERE name='audit'").fetchone()
        audit = witness.execute("SELECT digest,disposition FROM audit WHERE op=? ORDER BY rowid", (label,)).fetchall() if available else []
    check = dict(case=label, expected=expected, actual=observed, effect=effects, audit=audit,
                 standalone_envelope_would_allow=envelope_only, preflight_ns=pre_ns,
                 digest=digest(body), approval=digest(approval), elapsed_ns=perf_counter_ns()-start)
    checks.append(check)
    assert observed == expected, check
    if expected in {"committed", "already-committed"}:
        assert effects == [(label, digest(body), digest(approval))]
    else:
        assert not effects, check
    if expected != "unavailable":
        assert audit[-1] == (digest(body), observed)
    return sigs


trial("pass", "committed")
trial("pass", "already-committed")
for key, value in {"subject":"other","environment":"remote","revision":8,"params":{"quantity":3},
                   "purpose":"another","effect":"other","target":"other","tenant":"sim-b","epoch":4}.items():
    trial("mutated-" + key, "denied", amendment={key:value})
for key, value in {"signer":"requester","subject":"approver","delegate":"approver","max_quantity":0}.items():
    trial("wrong-" + key, "denied", grant_change={key:value})
for key in ("max_quantity", "from", "expires"):
    trial("boolean-grant-" + key, "denied", grant_change={key:True})
for key in ("epoch", "revision"):
    trial("boolean-request-" + key, "denied", amendment={key:True})
trial("boolean-clock", "denied", now=True)
for stage in range(3):
    trial("unsigned-" + str(stage), "denied", wrong=stage)
trial("expired", "denied", now=20)
trial("future", "denied", now=1)
ctrl.execute("DELETE FROM policy")
trial("missing-live-source", "denied")
ctrl.execute("INSERT INTO policy VALUES('sim-a','source-A',3,7,1)")
ctrl.execute("UPDATE policy SET enabled=0")
trial("revoked", "denied")
ctrl.execute("UPDATE policy SET enabled=1,rev=8")
trial("stale-source", "denied")
ctrl.execute("UPDATE policy SET rev=7")
ctrl.execute("ALTER TABLE audit RENAME TO offline_audit")
trial("audit-outage", "unavailable")
ctrl.execute("ALTER TABLE offline_audit RENAME TO audit")
ctrl.execute("BEGIN IMMEDIATE")
ctrl.execute("UPDATE policy SET epoch=4")
started = Event()


def waiting_submit():
    started.set()
    return trial("revocation-serializes-first", "denied")


with ThreadPoolExecutor(max_workers=1) as pool:
    future = pool.submit(waiting_submit)
    assert started.wait(2)
    ctrl.commit()
    future.result()
ctrl.execute("UPDATE policy SET epoch=3")
trial("accepted-before-withdrawal", "committed")
ctrl.execute("UPDATE policy SET enabled=0")
assert ctrl.execute("SELECT count(*) FROM effect").fetchone() == (2,)
ctrl.close()
raw = b"".join((json.dumps(row) + "\n").encode() for row in checks)
(out / "source-readback.jsonl").write_bytes(raw)
root = lab.parents[1]
manifest = dict(node="X-SCOPE-W02-T02", producer="Codex /root/core", at=datetime.now(timezone.utc).isoformat(),
                scope="Local signed, single-source approval binding at the SQLite fixture transaction boundary",
                sources={f.relative_to(root).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in (lab/"gate.py",lab/"trial.py")},
                assertions=len(checks), effects=2, rejected_or_unavailable=sum(c["actual"] in {"denied","unavailable"} for c in checks),
                observations_sha256=hashlib.sha256(raw).hexdigest(), source_snapshot_sha256=hashlib.sha256(db.read_bytes()).hexdigest(),
                alternative="Same credentials, requests and signatures through standalone preflight and source-fenced commit",
                replay_comparison_disagreements=[c["case"] for c in checks if c["standalone_envelope_would_allow"] and
                                                 c["actual"] not in {"committed","already-committed"}],
                limits="Bound to the synthetic principals, fixture clock, explicit source tuple and SQLite transaction domain",
                rollback="Discard the isolated fixture database. Restore a fresh synthetic source on each replay.",
                costs="One local source lock and one audit insert per attempt. No external calls or costs.")
plan = next(root.parent.glob("EAIEF*G1-r1_zh.zip"))
signed_plan = plan.read_bytes()
assert hashlib.sha256(signed_plan).hexdigest() == "2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"
with ZipFile(BytesIO(signed_plan)) as z:
    nodes = json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"]
    criteria = json.loads(z.read("EAIEF_development programme/gates/poc_exit.json"))["assertions"]
node = next(n for n in nodes if n["id"] == manifest["node"])
bounds = {
    "P01": (["P01.2","P01.3"], "Local signed request map and retries. SDK compatibility remains with A10."),
    "P02": (["P02.1","P02.3"], "At this local write source. Audit outage is observed by the independent harness; enterprise PEPs and SLOs are outside."),
    "P04": (["P04.1"], "Missing local source, authorization or budget ceiling stops effect. No global obligation cycle or retrieval claim."),
    "P09": (["P09.1","P09.2","P09.6"], "High-risk local marker only. External action, compensation and unknown delivery require separate sources."),
    "P10": (["P10.2"], "Effect path rechecks source policy after revocation; no knowledge publication/cache claim."),
    "P11": (["P11.3"], "One fixed executor can only use the approved signed request; no hosted model/tool account."),
    "P13": (["P13.2","P13.3"], "Wrong environment and unavailable evidence stop the marker; no engineering deployment tool runs."),
    "P14": (["P14.1"], "Measured one local serializable source. No product capacity or recovery target granted."),
}
assert set(bounds) == set(node["detail"]["poc"])
manifest["frozen_operation"] = node["detail"]["operation"]
manifest["frozen_sources"] = node["detail"]["inputs"]
manifest["criteria"] = {p:{"bounded":{v["id"]:v["criterion"] for v in criteria if v["id"] in ids},"limit":limit}
                        for p,(ids,limit) in bounds.items()}
manifest["runtime"] = {"python":sys.version,"sqlite":sqlite3.sqlite_version,
                       "canonicalizer":rfc8785.__name__, "signature":"Ed25519",
                       "usage":"Previously installed local Python service lab, research only; no redistribution."}
manifest["latencies_ns"] = {field:sorted(c[field] for c in checks)[(95*len(checks)+99)//100-1]
                            for field in ("elapsed_ns","preflight_ns")}
(out / "manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
print(json.dumps({"assertions":len(checks),"effects":2}))
