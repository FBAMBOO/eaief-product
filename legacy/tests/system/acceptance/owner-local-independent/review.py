"""Independently reduce the two retained source snapshots and verify the release receipts."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

ROOT = Path(__file__).resolve().parents[4]


def digest(raw):
    return sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def aggregate(snapshot):
    daily = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for index, table in enumerate(("work_fact", "time_fact")):
        ids = set()
        for key, emp, day, mode, qty in snapshot[table]:
            assert key not in ids
            ids.add(key)
            if mode != "production" or day[:7] not in ("2026-10", "2026-11") or int(day[-2:]) > 20:
                continue
            team, = [team for employee, team, start, end in snapshot["employee_dim"]
                     if employee == emp and start <= day < end]
            daily[day, team][index] += Decimal(str(qty))
    months = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for (day, team), (units, hours) in daily.items():
        months[day[:7], team][0] += units
        months[day[:7], team][1] += hours
    return ([[*key, int(n), float(h)] for key, (n, h) in sorted(daily.items())],
            [[*key, int(n), float(h), float(n/h)] for key, (n, h) in sorted(months.items())])


def worksheet(raw):
    with ZipFile(BytesIO(raw)) as x:
        xml = ElementTree.fromstring(x.read("xl/worksheets/sheet1.xml"))
    rows = [["".join(c.itertext()) for c in row.findall("{*}c")] for row in xml.findall(".//{*}row")]
    return [row for row in rows if row]


def review(folder):
    manifest, build = (read(folder / name) for name in ("manifest.json", "build.json"))
    checks = []

    def expect(label, actual, expected):
        if actual != expected:
            raise ValueError((folder.name, label, actual, expected))
        checks.append(label)

    for name, pin in manifest["raw"].items():
        expect("raw digest " + name, digest((folder / name).read_bytes()), pin)
    build_id = digest(rfc8785.dumps(build))
    expect("canonical build", manifest["build_id"], build_id)
    invocations, computed = [], {}
    with ZipFile(folder / "ci.zip") as z:
        expect("all retained build members intact", z.testzip(), None)
        for rev in ("v1", "v2"):
            prefix = "observations/" + rev + "/"
            source = json.loads(z.read(prefix + "source.json"))
            watermark = digest(json.dumps(source, sort_keys=True, separators=(",", ":")).encode())
            days, months = aggregate(source)
            computed[rev] = days
            actual = read(folder / (rev + "-analysis.json"))
            expect(rev + " same measured physical watermark", [manifest["source_watermarks"][rev], actual["query"]["watermark"]], [watermark]*2)
            expect(rev + " daily direct keyed source vs frozen example", days, read(folder/"gold.json")[rev])
            expect(rev + " daily direct keyed source vs compiled model", days, read(folder/(rev+"-manager-day.json")))
            expect(rev + " monthly direct source vs product CLI", months, actual["query"]["rows"])
            run = json.loads(z.read(prefix + "run_results.json"))
            invocations.append(run["metadata"]["invocation_id"])
            expect(rev + " real dbt nodes and statuses", sorted(row["status"] for row in run["results"]), ["pass"]*8+["success"])
            for team in ("A", "B"):
                output = build["outputs"][rev + "/" + team]
                workbook = z.read(output["path"])
                expected = [[m, str(n)] for m, t, n, h, rate in months if t == team]
                header = f"Team {team} | Count {len(expected)} | Total {sum(int(n) for m,n in expected)}"
                expect(rev + "/" + team + " directly rendered spreadsheet cells", worksheet(workbook), [[header], *expected])
                expect(rev + "/" + team + " build pins raw worksheet and native CI", [output["sha256"], output["dbt_manifest"], output["dbt_results"], output["dbt_invocation"]],
                       [digest(workbook), digest(z.read(prefix+"manifest.json")), digest(z.read(prefix+"run_results.json")), invocations[-1]])
        gaps = read(folder/"data-gaps.json")
        expect("three data-quality counterexamples", sorted((k, v["state"]) for k,v in gaps.items()),
               [(k,"gap") for k in ("ambiguous-assignment","missing-day","zero-hours")])
        denied, *events = read(folder/"release-readback.json")
        expect("closed-window refusal and independent snapshots", [denied["reason"], denied["before"], denied["after"]],
               ["Closed release window", {"active":[],"events":[]}, {"active":[],"events":[]}])
        with TemporaryDirectory() as temp:
            files = [Path(temp)/name for name in ("synthetic-public-keys.sqlite","release-journal.sqlite")]
            for file in files:
                file.write_bytes(z.read(file.name))
            with closing(sqlite3.connect(files[0].as_uri()+"?mode=ro",uri=True)) as db:
                keys = dict(db.execute("SELECT role,public_key FROM role_key WHERE tenant='site_east'"))
            expect("two different signing roles and keys", [sorted(keys),len(set(keys.values()))], [["ci","release"],2])
            with closing(sqlite3.connect(files[1].as_uri()+"?mode=ro",uri=True)) as db:
                raw = db.execute("SELECT tenant,team,prior,next,verb,receipt FROM changes ORDER BY seq").fetchall()
                expect("three total journal entries including rollback", len(raw), 3)
                prior = None
                for row, rev, event in zip(raw, ["v1","v2","v1"], events, strict=True):
                    tenant, team, pred, target, verb, byte_receipt = row
                    record=json.loads(byte_receipt)
                    auth=record["approval"]
                    for role in ("ci","release"):
                        Ed25519PublicKey.from_public_bytes(keys[role]).verify(bytes.fromhex(record[role]),rfc8785.dumps(auth))
                    expect(rev + " pair of verified signatures binds admission, target and prior",
                           [auth["tenant"],auth["team"],auth["build"],auth["plan_sha256"],auth["watermark"],auth["previous"],auth["verb"]],
                           [tenant,team,build_id,build["plan_sha256"],rev,prior,verb])
                    expect(rev + " continuous source journal", [tenant,team,pred,target,verb], ["site_east","A",prior,event["active"],event["check"]])
                    binding, content = db.execute("SELECT binding,content FROM image WHERE id=?", (target,)).fetchone()
                    expect(rev + " target content equals original keyed workbook", [digest(binding), digest(content)],
                           [target,digest(z.read(build["outputs"][rev+"/A"]["path"]))])
                    prior = target
                expect("exact original image restored", [raw[0][3] == prior, raw[1][3] != prior, raw[2][4]],
                       [True, True, "rollback"])
                expect("one final physical target", db.execute("SELECT team,id FROM active").fetchall(), [("A", prior)])
    return {"source": folder.relative_to(ROOT).as_posix(), "manifest_sha256": digest((folder/"manifest.json").read_bytes()),
            "build_id": build_id, "invocation_ids": invocations, "manager_day": computed, "passed": checks}


def main(original, replay, out):
    primary, repeated = review(original), review(replay)
    assert primary["build_id"] != repeated["build_id"]
    assert len(set(primary["invocation_ids"] + repeated["invocation_ids"])) == 4
    assert primary["manager_day"] == repeated["manager_day"]
    report = {"reviewed_at": datetime.now(timezone.utc).isoformat(), "reviewer": "Codex /root/gatework",
              "method": "Independent replay in a fresh synthetic workspace and direct reads of both raw source snapshots, worksheet XML, database journal, signatures and target images.",
              "producer_run": primary, "independent_run": repeated, "review_source_sha256": digest(Path(__file__).read_bytes()),
              "disposition": "PASS_LOCAL_SUPPLEMENT", "system_cases": ["T-AC09-P","T-AC10-P","T-AC10-N","T-AC10-R"],
              "limits": "Native dbt/ReportViewer and local publication only. The report team is the synthetic manager dimension. Enterprise same-watermark comparison, CI/Fabric/SSRS and site acceptance remain open."}
    out.mkdir(parents=True,exist_ok=False)
    (out/"review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",encoding="utf8")
    print(len(primary["passed"]), len(repeated["passed"]), "checks in original and independent replay")


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
