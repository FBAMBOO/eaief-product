"""Check a restored SIM control database in a fresh process with no source database present."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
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

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "evidence/isolated-development/20261130"
TENANT = "synthetic-dr-acceptance"


def digest(raw):
    return sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def run_controller(phase, component_dir, database):
    sys.path.insert(0, str(component_dir))
    from manager import Deployments, PROFILES, ROLES, initialize

    session = json.load(sys.stdin)
    tokens = session["tokens"]
    if phase == "source":
        initialize(database)
        with closing(sqlite3.connect(database)) as db, db:
            for profile in PROFILES:
                db.execute("INSERT INTO live(tenant, profile) VALUES(?,?)", (TENANT, profile))
                db.executemany("INSERT INTO authority VALUES(?,?,?,?,?,?,1)", [
                    (digest(token.encode()), TENANT, profile, role, "sim-" + role, int(time.time()) + 600)
                    for role, token in tokens.items()])
    controller = Deployments(database, TENANT, bytes.fromhex(session["key"]), session["port"])
    result = {}
    for profile, config in PROFILES.items():
        def command(verb, revision, key, payload=None):
            return controller.command(tokens[ROLES[verb]], profile, verb, revision, key, payload)

        probe = {"label": "before-restore", "key_epoch": 1, "destination": "sim-local"}
        if phase == "source":
            for verb in ("config_propose", "config_validate", "config_activate"):
                active = command(verb, 0, verb, config)
            receipt = command("fixture_send", 1, "before", probe)
            snapshot = command("backup", 1, "snapshot")
            result[profile] = {"active": active, "dispatched": receipt, "snapshot": snapshot}
        elif phase == "restored":
            snapshot = session["prepared"][profile]["snapshot"]["encrypted_snapshot_ref"]
            restored = command("restore_isolated", 1, "isolate", snapshot)
            ref = restored["isolation_ref"]
            verified = command("verify_restore", 1, "verify", ref)
            enabled = command("restore_enable_traffic", 1, "enable", ref)
            repeated = command("fixture_send", 1, "before", probe)
            probe["label"] = "after-restore"
            new = command("fixture_send", 1, "after", probe)
            result[profile] = {"restore": restored, "verify": verified, "enable": enabled,
                               "repeat": repeated, "new": new, "health": command("health", 1, "read")}
        else:
            raise ValueError("Invalid controller phase")
    print(json.dumps({"pid": os.getpid(), "profiles": result}))


def run(out):
    candidate = BASE / "product-candidate/EAIEF-SIM.zip"
    handoff_dir = BASE / "integration/F5-handoff-001"
    handoff = read(handoff_dir / "manifest.json")
    candidates = [(candidate, read(BASE / "ledger-review-001/review.json")["package_sha256"]),
                  (handoff_dir / handoff["archive"], handoff["archive_sha256"])]
    checks = []

    def expect(name, actual, expected):
        checks.append({"check": name, "actual": actual, "expected": expected})
        if expected != actual:
            raise ValueError(f"Check failed: {name}: {actual!r} (expected {expected!r})")

    source, hashes, received = {}, {}, []
    for archive, expected_sha in candidates:
        pin = digest(archive.read_bytes())
        expect(archive.name, pin, expected_sha)
        hashes[archive.relative_to(ROOT).as_posix()] = pin
        with ZipFile(archive) as z:
            index = json.loads(z.read("inventory.json"))
            index = index.get("files", index)
            for name in ("manager.py", "profiles.json", "schema.sql"):
                member = "ops/deploy/" + name
                raw = z.read(member)
                expect(archive.name + " " + member, digest(raw), index[member])
                if name in source:
                    expect("same component in both archives: " + name, digest(raw), digest(source[name]))
                else:
                    source[name] = raw

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/fixture":
                self.send_error(404)
                return
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with TemporaryDirectory(prefix="eaief-dr-") as tmp, HTTPServer(("127.0.0.1", 0), Receiver) as server:
        base = Path(tmp)
        component_dir = base / "sealed"
        component_dir.mkdir()
        for name, raw in source.items():
            (component_dir / name).write_bytes(raw)
        role_names = ["admin", "validator", "release_manager", "auditor", "backup_operator", "restore_operator", "broker"]
        session = {"tokens": {r: secrets.token_hex(24) for r in role_names},
                   "key": secrets.token_hex(32), "port": server.server_port}
        listener = Thread(target=server.serve_forever, daemon=True)
        listener.start()

        def invoke(phase, path):
            args = [sys.executable, "-I", "-B", "-X", "utf8", __file__, phase, component_dir, path]
            child = subprocess.run(args, input=json.dumps(session).encode(), stdout=subprocess.PIPE,
                                   check=True, timeout=90)
            return json.loads(child.stdout)

        original, copy = (base / name / "control.sqlite" for name in ("primary", "standby"))
        original.parent.mkdir()
        copy.parent.mkdir()
        try:
            before = invoke("source", original)
            session["prepared"] = before["profiles"]
            with closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as db:
                with closing(sqlite3.connect(copy)) as dest:
                    db.backup(dest)
            original.unlink()
            expect("source database absent before recovery", original.exists(), False)
            recovery_started = time.perf_counter()
            after = invoke("restored", copy)
            recovery_ms = round((time.perf_counter() - recovery_started) * 1000, 3)
            expect("fresh controller process", before["pid"] != after["pid"], True)
        finally:
            server.shutdown()
            listener.join()
        with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
            expect("restored SQLite integrity", db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            for mode, profile in before["profiles"].items():
                recovered = after["profiles"][mode]
                ref = recovered["restore"]["isolation_ref"]
                active = profile["active"]["candidate_sha256"]
                expect(mode + " restored pin", recovered["health"]["candidate_sha256"], active)
                expect(mode + " restored verification and activation",
                       [recovered["verify"]["validation_ref"], recovered["enable"]["activation_ref"]], [ref, ref])
                expect(mode + " persisted serving object",
                       list(db.execute("SELECT revision,sha,serving_ref FROM live WHERE tenant=? AND profile=?",
                                       (TENANT, mode)).fetchone()), [1, active, ref])
                expect(mode + " original receipt retained", recovered["repeat"], profile["dispatched"])
                expect(mode + " recovered delivery", recovered["new"], {"status": "sent", "request_key": "after"})
                expect(mode + " independent receiver keys and effects",
                       [[r["request_key"], r["label"]] for r in received if r["profile"] == mode],
                       [["before", "before-restore"], ["after", "after-restore"]])
                expect(mode + " journaled receipt count",
                       db.execute("SELECT COUNT(*) FROM audit WHERE tenant=? AND profile=? AND verb='fixture_receipt'"
                                  " AND outcome='sent'", (TENANT, mode)).fetchone()[0], 2)
    summary = {"scope": "synthetic local Windows host, fresh SQLite backup path and controller process",
               "finished_at": datetime.now(timezone.utc).isoformat(), "archives": hashes,
               "runner_sha256": digest(Path(__file__).read_bytes()), "runtime": sys.version.split()[0],
               "sqlite": sqlite3.sqlite_version, "checks": checks, "checks_passed": len(checks),
               "source_process": before, "recovery_process": after, "receiver": received,
               "recovery_wall_ms_including_process_start": recovery_ms, "stage_acceptance": None,
               "remaining": ["site-specific KMS custody and independent failure domains",
                             "named site, authorized release/rollback windows, signed RPO/RTO and operating budget",
                             "real cutover, independent site readback and stage signatures"]}
    out.mkdir(parents=True, exist_ok=False)
    (out / "readback.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"{len(checks)} checks passed, {len(received)} receiver effects across {len(after['profiles'])} profiles")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        run(Path(sys.argv[1]).resolve())
    else:
        run_controller(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
