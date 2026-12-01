"""Replay the sealed restore test and independently reconcile the surviving controller database."""
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as restart


def pin(raw):
    return sha256(raw).hexdigest()


def ref(path):
    return {"path": path.relative_to(restart.ROOT).as_posix(), "sha256": pin(path.read_bytes())}


def check_profile(db, mode, template, replay, original):
    ns = (restart.TENANT, mode)
    before = replay["source_process"]["profiles"][mode]
    after = replay["recovery_process"]["profiles"][mode]
    candidate = pin(json.dumps(template, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    history = db.execute("SELECT revision,pin,body FROM history WHERE tenant=? AND profile=?", ns).fetchall()
    assert len(history) == 1
    revision, history_pin, body = history[0]
    assert revision == 1 and history_pin == candidate == pin(body) and json.loads(body) == template
    assert before["active"]["candidate_sha256"] == original["source_process"]["profiles"][mode]["active"]["candidate_sha256"] == candidate
    audited = db.execute("SELECT verb,actor,revision,request_key,outcome FROM audit "
                         "WHERE tenant=? AND profile=? ORDER BY id", ns).fetchall()
    expected_verbs = ["config_propose", "config_validate", "config_activate", "fixture_send",
                      "fixture_receipt", "backup", "restore_isolated", "verify_restore",
                      "restore_enable_traffic", "fixture_send", "fixture_receipt", "health"]
    expected_roles = ["admin", "validator", "release_manager", "broker", "broker", "backup_operator",
                      "restore_operator", "validator", "release_manager", "broker", "broker", "auditor"]
    assert [r[0] for r in audited] == expected_verbs
    assert [r[1] for r in audited] == ["sim-" + role for role in expected_roles]
    assert [r[2] for r in audited] == [0, 0, 0] + [1] * 9
    assert all(outcome == ("sent" if verb == "fixture_receipt" else "OK") for verb, _, _, _, outcome in audited)
    stages = db.execute(
        "SELECT s.verb,a.role,a.actor FROM stages s JOIN authority a "
        "ON s.tenant=a.tenant AND s.profile=a.profile AND s.auth=a.token_hash "
        "WHERE s.tenant=? AND s.profile=? AND s.rev=0 AND s.pin=? AND a.enabled=1 ORDER BY s.verb", (*ns, candidate)).fetchall()
    assert stages == [("config_propose", "admin", "sim-admin"), ("config_validate", "validator", "sim-validator")]
    recovery = db.execute(
        "SELECT r.ref,r.revision,r.pin,r.body,r.state,a.actor,v.actor FROM recovery r "
        "JOIN authority a ON r.tenant=a.tenant AND r.profile=a.profile AND r.restorer=a.token_hash "
        "JOIN authority v ON r.tenant=v.tenant AND r.profile=v.profile AND r.validator=v.token_hash "
        "WHERE r.tenant=? AND r.profile=? AND a.role='restore_operator' AND v.role='validator'", ns).fetchall()
    restore = after["restore"]["isolation_ref"]
    assert recovery == [(restore, 1, candidate, body, "active", "sim-restore_operator", "sim-validator")]
    assert db.execute("SELECT revision,pin FROM replay_anchor WHERE tenant=? AND profile=? AND ref=?",
                      (*ns, restore)).fetchall() == [(1, candidate)]
    assert db.execute("SELECT revision,sha,body,serving_ref FROM live WHERE tenant=? AND profile=?",
                      ns).fetchall() == [(1, candidate, body, restore)]
    assert after["health"]["active"] and after["health"]["candidate_sha256"] == candidate
    assert after["verify"]["validation_ref"] == after["enable"]["activation_ref"] == restore
    receipts = {key: json.loads(value) for key, value in db.execute(
        "SELECT request_key,result FROM requests WHERE tenant=? AND profile=? AND actor='sim-broker'", ns)}
    assert receipts == {"before": {"status": "sent", "request_key": "before"}, "after": {"status": "sent", "request_key": "after"}}
    assert receipts["before"] == before["dispatched"] == after["repeat"] and receipts["after"] == after["new"]
    assert [r[3] for r in audited if r[0] == "fixture_receipt"] == ["before", "after"]
    observed = [row for row in replay["receiver"] if row["profile"] == mode]
    assert observed == [{"tenant": ns[0], "profile": mode, "request_key": k, "label": k + "-restore", "revision": 1}
                        for k in ("before", "after")]
    return {"configuration_sha256": candidate, "template_at_revision": 1, "serving_ref": restore,
            "audit": audited, "approval_by_candidate": stages, "recovery_state": recovery[0][4:],
            "persisted_broker_results": receipts, "http_receiver": observed}


def review(output):
    first = restart.BASE / "integration/F5-independent-restart-001/readback.json"
    original = json.loads(first.read_bytes())
    runner = Path(restart.__file__)
    assert pin(runner.read_bytes()) == original["runner_sha256"]
    package = restart.BASE / "product-candidate/EAIEF-SIM.zip"
    assert pin(package.read_bytes()) == "04be9b907a38e9b26219f3192faed61cca02dfcdaad0af048db11698aef0148c"
    with ZipFile(package) as archive:
        profiles = json.loads(archive.read("ops/deploy/profiles.json"))
    assert set(profiles) == {"local", "private", "public", "hybrid"}
    with TemporaryDirectory(prefix="eaief-review-restore-") as temp:
        fresh = Path(temp)
        # Keep the independent run's standby copy available for read-only native queries.
        with patch.object(restart, "TemporaryDirectory", lambda **_: nullcontext(fresh)):
            restart.run(fresh / "observation")
        replay_bytes = (fresh / "observation/readback.json").read_bytes()
        replay = json.loads(replay_bytes)
        assert replay["archives"] == original["archives"]
        assert replay["checks_passed"] == original["checks_passed"] == 42
        assert replay["source_process"]["pid"] != replay["recovery_process"]["pid"]
        assert len(replay["receiver"]) == 8 and not (fresh / "primary/control.sqlite").exists()
        standby = fresh / "standby/control.sqlite"
        with closing(sqlite3.connect(standby.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            results = {mode: check_profile(db, mode, template, replay, original) for mode, template in profiles.items()}
    output.mkdir(parents=True, exist_ok=False)
    replay_path = output / "readback.json"
    replay_path.write_bytes(replay_bytes)
    evidence = {"schema": "eaief-isolated-restore-independent-review-v1", "reviewer": "Codex /root/intakeaudit",
                "reviewed_at": datetime.now(timezone.utc).isoformat(), "reviewed_original": ref(first),
                "runner": ref(runner), "independent_verifier": ref(Path(__file__).resolve()),
                "independent_readback_sha256": pin(replay_bytes), "scope": "four synthetic profiles on one local host",
                "profiles": results, "observed_http_effects": 8, "verdict": "PASS_IN_ISOLATION",
                "stage_acceptance": None, "limits": replay["remaining"]}
    (output / "review.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print("4 role/candidate journals and restored objects verified; 8 observed loopback receipts")


if __name__ == "__main__":
    review(Path(sys.argv[1]).resolve())
