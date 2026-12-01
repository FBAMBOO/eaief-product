"""Recompute report CI results from the receiving Git object graph and original native inboxes."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from system_source_acceptance import ROOT, BASE, read, ref, save

AREA = BASE / "remediation-025/report-ci"


def verify():
    end, = AREA.glob("attempt-*/execution.json")
    record = read(end)
    plan_path = AREA / "registration.json"
    plan = read(plan_path)
    assert record["registration"] == ref(plan_path) and plan["registered_at"] <= record["started_at"] <= record["ended_at"]
    for link in [plan["runner"], plan["candidate"], record["bundle"], *plan["prior_native"]]:
        assert ref(ROOT / link["path"]) == link
    signed = plan["deliveries"]
    rows = {r["key"]: r for r in record["rows"]}
    assert len(rows) == len(record["rows"]) == 66 and rows.keys() == signed.keys()
    counts = Counter()
    changes = set()
    with TemporaryDirectory(prefix="report-ci-review-") as tmp:
        repo = Path(tmp) / "audit.git"
        subprocess.run(["git", "clone", "--mirror", str(ROOT / record["bundle"]["path"]), str(repo)], check=True, capture_output=True)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args])
        git("fsck", "--strict", "--full")
        for events in (p for p in plan["prior_native"] if p["path"].endswith("events.json")):
            folder = (ROOT / events["path"]).parent
            data = read(folder / "events.json")
            marks = {s["round"]: s["watermark"] for s in data["stages"]}
            history = git("rev-list", "--reverse", folder.name).decode().splitlines()
            assert len(history) == len(data["deliveries"]) == 11
            with closing(sqlite3.connect((folder / "recipient.sqlite").as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
                for oid, evt in zip(history, data["deliveries"], strict=True):
                    native = evt["native"]
                    key = f"{folder.name}/{native['seq']}"
                    m = json.loads(git("show", oid + ":manifest.json"))
                    body = git("show", oid + ":report.xlsx")
                    assert db.execute("select workbook from report_delivery where release_seq=?", (native["seq"],)).fetchone() == (body,)
                    assert m == signed[key] and m["watermark"] == marks[int(native["watermark"].split("-")[1])]
                    assert rows[key]["oid"] == oid and m["sha256"] == native["sha256"] == rows[key]["readback"] == sha256(body).hexdigest()
                    assert "verified " + key + " " + oid + " " + m["watermark"] in rows[key]["hook"]
                    counts[m["action"]] += 1
                    if m["action"] == "rollback":
                        assert m["version"] == "round-00" and git("show", history[0] + ":report.xlsx") == body
                    elif m["version"] != "round-00":
                        changes.add(m["watermark"])
    denied = record["refused"]
    assert denied["code"] != 0 and denied["before"] == denied["after"] and "pre-receive hook declined" in denied["log"]
    assert counts == {"deploy": 36, "rollback": 30} and len(changes) == 30
    out = AREA / "independent-review.json"
    report = dict(candidate=plan["candidate"], registration=ref(plan_path), execution=ref(end), recalculator=ref(Path(__file__).resolve()),
        operations=dict(native_receiver_commits=66, changed_watermarks=30, rollback=30, unregistered_publish_effects=0),
        scope="Local Git receive pipeline accepted original authorized workbook bytes per source watermark and restored exact baseline bytes. Dedicated managed Fabric/OneLake, SSRS and hosted CI still require their own receipts.")
    if out.exists():
        assert report == read(out)
    else:
        save(out, report)
    return ref(out)


if __name__ == "__main__":
    print(json.dumps(verify()))
