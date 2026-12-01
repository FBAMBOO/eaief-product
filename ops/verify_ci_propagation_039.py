"""Read the 024 native CI snapshots to verify dbt testing, late edits and receiver timings."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sqlite3
from zipfile import ZipFile

from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


RUN = OUT.parent / "remediation-037/node-work/buildbot/run/002"
TABLES = ("employee_dim", "time_fact", "work_fact")
MODEL = "model.ei_sim.fct_employee_productivity_daily"


def duration_ms(start, end):
    assert start <= end
    return round((end - start).total_seconds() * 1000, 3)


def distribution(values):
    values = sorted(values)
    return {"n": len(values), "min_ms": values[0], "max_ms": values[-1],
            **{f"p{p}_ms": values[ceil(len(values) * p / 100) - 1] for p in (50, 90, 95)}}


def dbt_observation(archive, image, raw_tables):
    folder = "ci/" + image["path"].rsplit("/", 1)[0]
    assert json.loads(archive.read(folder + "/source.json")) == raw_tables
    def artifact(filename, field):
        data = archive.read(folder + "/" + filename)
        assert sha256(data).hexdigest() == image[field]
        return json.loads(data)
    manifest = artifact("manifest.json", "dbt_manifest")
    results = artifact("run_results.json", "dbt_results")
    mid = manifest["metadata"]
    assert mid["invocation_id"] == results["metadata"]["invocation_id"] == image["dbt_invocation"]
    assert mid["adapter_type"] == "duckdb" and mid["dbt_version"] == results["metadata"]["dbt_version"]
    model = manifest["nodes"][MODEL]
    assert model["compiled"] and model["compiled_code"].strip()
    assert set(model["depends_on"]["nodes"]) == {"source.ei_sim.approved." + table for table in TABLES}
    required = {k for k, v in manifest["nodes"].items() if v["resource_type"] in {"test", "model"}}
    rows = results["results"]
    assert {r["unique_id"] for r in rows} == required and len(rows) == len(required) == 9
    for row in rows:
        if row["unique_id"] == MODEL:
            assert row["status"] == "success"
        else:
            assert row["status"] == "pass" and row["failures"] == 0
    return dict(id=mid["invocation_id"], adapter=mid["adapter_type"], version=mid["dbt_version"], tests=len(rows)-1,
                manifest=image["dbt_manifest"], results=image["dbt_results"])


def verify():
    review_pin = ref(OUT.parent / "review/reference-ci-037.json")
    review = read(checked(review_pin))
    end = read(checked(review["execution"]))
    candidate = end["candidate"]
    assert candidate == review["run_binding"]["candidate"] == ref(OUT.parent / "release-024/candidate/EAIEF-REF.zip")
    assert review["execution"] == ref(RUN / "end.json")
    summary = read(checked(end["summary"]))
    snapshots, deliveries, invocations = [], [], []
    for group in sorted((RUN / "native").glob("group-*")):
        events_pin, zip_pin, inbox_pin = [ref(group / k) for k in ("events.json", "native.zip", "recipient.sqlite")]
        assert all(p in review["run_binding"]["raw"] for p in (events_pin, zip_pin, inbox_pin))
        events = read(checked(events_pin))
        assert events["candidate"] == candidate["sha256"]
        with ZipFile(checked(zip_pin)) as archive:
            outputs = json.loads(archive.read("ci/verified.json"))["outputs"]
            previous = None
            by_label = {}
            for st in events["stages"]:
                label = f"round-{st['round']:02}"
                image = outputs[label + "/A"]
                with closing(sqlite3.connect(":memory:")) as db:
                    db.deserialize(archive.read("replicas/" + label + ".sqlite"))
                    assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
                    tables = {table:[list(row) for row in db.execute("SELECT * FROM " + table + " ORDER BY rowid")] for table in TABLES}
                mark = sha256(json.dumps(tables, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
                assert mark == st["watermark"] == image["source_watermark"]
                by_label[label] = mark
                invocation = dbt_observation(archive, image, tables)
                invocations.append(dict(group=group.name, label=label, watermark=mark, **invocation))
                facts = {row[0]: row for row in tables["work_fact"]}
                assert len(facts) == len(tables["work_fact"])
                if previous is not None:
                    added, removed = facts.keys()-previous.keys(), previous.keys()-facts.keys()
                    modified = [key for key in previous.keys() & facts.keys() if previous[key] != facts[key]]
                    assert added | removed <= {"late-reference"} and modified == ["2026-10-01:e1:w1"]
                    assert (len(added),len(removed)) == (st["inserted_late_rows"],st["deleted_late_rows"])
                    if added or removed:
                        row = (facts if added else previous)["late-reference"]
                        assert row[2] < max(r[2] for r in facts.values())
                    commit, backup, queryable = map(datetime.fromisoformat, (st["commit"],st["mirror_backup_finished"],st["queryable"]))
                    assert commit <= backup <= queryable
                    snapshots.append(dict(group=group.name, round=st["round"], watermark=mark, inserted=len(added),
                                          deleted=len(removed), commit_to_queryable_ms=duration_ms(commit,queryable)))
                previous = facts
        with closing(sqlite3.connect(checked(inbox_pin).as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
            receipts = db.execute("SELECT release_seq,version,delivered_at,content_sha256 FROM report_delivery ORDER BY release_seq").fetchall()
        assert len(events["deliveries"]) == len(receipts) == 11
        for event,(seq,label,at,digest) in zip(events["deliveries"],receipts):
            assert (seq,label,digest) == (event["native"]["seq"],event["native"]["watermark"],event["native"]["sha256"])
            assert by_label[label] == event["watermark"]
            pub, recv = map(datetime.fromisoformat, (event["published"],event["received"]))
            physical = datetime.fromtimestamp(at,timezone.utc)
            assert pub <= physical <= recv
            deliveries.append(dict(group=group.name,seq=seq,action=event["verb"],watermark=event["watermark"],
                publish_to_durable_ms=duration_ms(pub,physical),publish_to_readback_ms=duration_ms(pub,recv)))
    assert sorted(r["round"] for r in snapshots) == list(range(1,31))
    assert len(invocations) == len({v["id"] for v in invocations}) == 36
    assert len({s["watermark"] for s in snapshots}) == 30
    totals = Counter({k:sum(row[k] for row in snapshots) for k in ("inserted","deleted")})
    assert (totals["inserted"],totals["deleted"]) == (summary["late_insertions"],summary["actual_deletions"])
    times = {name:distribution([r[name] for r in group]) for name,group in
             [("commit_to_queryable_ms",snapshots),("publish_to_durable_ms",deliveries),("publish_to_readback_ms",deliveries)]}
    assert times["commit_to_queryable_ms"]["p95_ms"] == summary["p95_commit_to_queryable_ms"]
    assert times["publish_to_readback_ms"]["p95_ms"] == summary["p95_publish_to_receipt_ms"]
    return immutable(RUN / "propagation-dbt-review.json", dict(program=ref(Path(__file__).resolve()), candidate=candidate, formal_ci=review_pin,
        late_changes=totals,invocations=invocations,dbt_tests_passed=sum(v["tests"] for v in invocations),
        snapshots=snapshots,deliveries=deliveries,distributions=times,
        scope="Same Buildbot 002, 024 package, isolated DuckDB dbt runs, SQLite replicas and physical recipient. Six starting snapshots repeat the pre-batch business facts. The producer's commit/backup/query timestamps and observer readback bound the local timing window; the receiver's durable timestamps are independently stored."))


if __name__ == "__main__":
    print(verify())
