"""Independent readback of the current isolated context inspector and receiver."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = ROOT / "integrations/20261130/context-inspector/workspace.py"


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def main(out, subject):
    out.mkdir(parents=True, exist_ok=False)
    subject = subject.resolve()
    registered = json.loads(subject.read_bytes())
    for relative, expected in registered["components"].items():
        if sha256((ROOT/relative).read_bytes()).hexdigest() != expected:
            raise ValueError("The registered U04 implementation has changed")
    api = runpy.run_path(str(WORKSPACE))
    checks = {}
    def check(name, value):
        checks[name] = bool(value)
        if not value:
            raise AssertionError(name)
    with TemporaryDirectory(prefix="eaief-u04-second-reader-", ignore_cleanup_errors=True) as temp:
        home = Path(temp)
        with api["running"](home, api["defaults"]()) as (state, source, space, scopes):
            from eaief.ui.__main__ import http
            def request(actor, body=None):
                status, data, _ = http(state["port"], state["actors"][actor], "/api/views/U04", body)
                return status, json.loads(data)
            def rows(actor):
                status, data = request(actor)
                check(actor + " listing", status == 200)
                return data["items"]
            requester, auditor = "context-requester", "context-auditor"
            limited = rows(auditor)[0]
            check("auditor has only U04", scopes[auditor] == ["U04"])
            check("ordinary task analyst denied", request("task-analyst")[0] == 403)
            owner = rows(requester)[0]
            check("same native summary, separately scoped revisions", owner["summary"] == limited["summary"] and owner["revision"] != limited["revision"])
            def action(record, op):
                return dict(operation=op, record_id=record["id"], revision=record["revision"], parameters={})
            database, = home.glob("resource-context/*/contexts.sqlite")
            def native_rows():
                with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
                    return [json.loads(r[0]) for r in db.execute("SELECT package FROM contexts ORDER BY revision")]
            snapshots = native_rows()
            check("exactly two original native revisions", [r["revision"] for r in snapshots] == [1, 2])
            sessions = list(space.views["U05"].service.sessions.values())
            check("single prepared task", len(sessions) == 1)
            chain, _ = sessions[0]
            observations = []
            for part, packet in zip(("v1","v2"), snapshots):
                saved = chain[part]
                received = saved["receipt"]["observed"]
                received_hash = digest(received["body"])
                check(part+" native snapshot", saved["context"] == packet and received["task"] == packet["task_id"])
                check(part+" actual receiver", received_hash == saved["receipt"]["body_sha256"] == received["sha256"] and received_hash in chain["receipts"])
                observations.append(dict(revision=packet["revision"], packet_sha256=digest(packet), received_sha256=received_hash,
                                         tokens=len(received["body"]["prompt"])))
            actual = limited["summary"]
            check("latest read matches original input", actual["metrics"]["input_tokens"] ==
                  dict(count=observations[-1]["tokens"],receipt=observations[-1]["received_sha256"],observation="actual"))
            check("source refs, budget and current revision", actual["reference"] == chain["v2"]["reference"] and
                  actual["budget"] == snapshots[-1]["budget"] and [i["source"] for i in actual["hard_atoms"]] ==
                  [r["ref"] for r in snapshots[-1]["selection_log"] if r["decision"]=="pinned"])
            for op in ("inspect","version_diff","inspect"):
                status, result = request(auditor, action(limited,op))
                check("auditor action "+op, status == 200 and result["result"]["summary"] == (actual["changes"] if op=="version_diff" else actual))
            check("native snapshots unchanged after repeated reads", snapshots == native_rows())
            with closing(sqlite3.connect(source)) as control, control:
                control.execute("UPDATE inspector_access SET enabled=0 WHERE actor=?", (auditor,))
            check("current auditor withdrawal", rows(auditor) == [] and request(auditor, action(limited,"inspect"))[0] == 409)
            check("remaining independently authorized reader", rows(requester) == [owner])
            with closing(sqlite3.connect(source)) as control, control:
                control.execute("UPDATE inspector_access SET enabled=1,revision=revision+1 WHERE actor=?", (auditor,))
            check("reinstated grant invalidates earlier reader reference", request(auditor,action(limited,"inspect"))[0]==409 and
                  rows(auditor)[0]["revision"]!=limited["revision"])
            with closing(sqlite3.connect(source)) as control, control:
                control.execute("UPDATE current_sources SET enabled=0 WHERE task=?", (owner["id"],))
            status, body = request(requester,action(owner,"inspect"))
            check("owner-source withdrawal stops existing reader", status in (403,409) and "summary" not in body)
            check("withdrawal left original packages immutable", snapshots == native_rows())
    evidence = dict(subject=subject.relative_to(ROOT).as_posix(), manifest_sha256=sha256(subject.read_bytes()).hexdigest(),
                    reviewer="Codex /root/caseflows, separate from U04 implementation", time_utc=datetime.now(timezone.utc).isoformat(),
                    boundary="Fresh local loopback service, synthetic isolated reads", source=observations, checks=checks,
                    checked_script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), disposition="passed_local_engineering")
    (out/"review.json").write_bytes(json.dumps(evidence,indent=2,ensure_ascii=False).encode())
    print(len(checks),"passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
