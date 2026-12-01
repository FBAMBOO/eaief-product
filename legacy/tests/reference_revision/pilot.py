"""Execute the read-only CAP-01 and CAP-02 reference pilot. The runner never opens the gold file."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("pilot-fixture.json")
SNAPSHOT = ROOT / "evidence/isolated-development/20261130/product-candidate/EAIEF-SIM.zip"
REVISED = ROOT / "evidence/reference-revision/20261130/reference-product-001/EAIEF-REF.zip"
ENTRY = "integrations/20261130/analysis-workspace/workspace.py"
GOLD_PIN = "7a6aa1bb86530fcdcf1ffd8db8d312796736169613d3fcd5b302aa89e0972453"


def now():
    return datetime.now(timezone.utc)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, record):
    with path.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(record, fp, indent=2, ensure_ascii=False, allow_nan=False)
        fp.write("\n")


def run(out, candidate):
    out.mkdir(parents=True, exist_ok=False)
    fixture = json.loads(FIXTURE.read_bytes())
    start = now()
    stop = start + timedelta(minutes=15)
    allowed = ("productivity", "restore", "empty-catalog", *fixture["queries"]["rules_as_of"])
    allowed += ("wrong-source", "wrong-months", "wrong-watermark", "legacy-default", "selected-template")
    protocol = dict(id=fixture["scope"], issuer="Codex /root/reftrial, reference test operator",
                    scope="local synthetic pilot only", data=fixture["scope"], operations=allowed,
                    candidate_sha256=digest(candidate), runner_sha256=digest(Path(__file__)),
                    fixture_sha256=digest(FIXTURE), independent_gold_sha256=GOLD_PIN,
                    dataset_class="locally authored synthetic", begins=start.isoformat(), ends=stop.isoformat(),
                    maximum_calls=len(allowed), roles=["read-only metric analyst", "active policy reader"],
                    source_watermark="SHA-256 of source facts; observe before and after pilot",
                    recovery="fresh database restored from native SQLite backup", network="local product runtime only")
    save(out / "protocol.json", protocol)
    assert protocol["candidate_sha256"] == json.loads(candidate.with_name("build.json").read_bytes())["candidate_sha256"]
    with TemporaryDirectory(prefix="eaief-ref3-") as temp:
        home = Path(temp).resolve()
        with ZipFile(candidate) as archive:
            files = json.loads(archive.read("inventory.json"))
            assert set(files) | {"inventory.json"} == set(archive.namelist())
            for name, pin in files.items():
                path = (home / name).resolve()
                raw = archive.read(name)
                assert path.is_relative_to(home) and sha256(raw).hexdigest() == pin
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)

        def invoke(entry, args):
            return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(home / entry),
                                   *map(str, args)], cwd=home, capture_output=True, timeout=125)

        inputs = [ROOT.parent / fname for fname in ("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip", "EAIEF_F2_E3_zh.zip")]
        opened = invoke("ops/unpack.py", [*inputs, home / ".runtime/verified"])
        assert opened.returncode == 0, opened.stderr.decode("utf8", errors="replace")
        sample = home / "seed"
        created = invoke(ENTRY, ["example", sample])
        assert created.returncode == 0, created.stderr.decode("utf8", errors="replace")
        source = out / "source.sqlite"
        with closing(sqlite3.connect(source)) as db, db:
            for table in ("work_fact", "time_fact", "employee_dim"):
                columns = fixture[table + "_columns"]
                db.execute("CREATE TABLE " + table + " (" + ",".join(columns) + ")")
                db.executemany("INSERT INTO " + table + " VALUES (" + ",".join("?" for _ in columns) + ")", fixture[table])
        restored = out / "restored.sqlite"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(restored)) as dest:
            src.backup(dest)
        save(out / "rules.json", {"documents": fixture["rules"]})
        template = json.loads((sample / "metric.json").read_bytes())
        calendar = fixture["calendar"]
        tables = {table: fixture[table] for table in ("work_fact", "time_fact", "employee_dim")}
        watermark = sha256(json.dumps(tables, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        def binding(path):
            locator = sha256(os.path.normcase(str(path.resolve())).encode()).hexdigest()
            return dict(profile=dict(template, months=calendar["months"], cutoff=calendar["cutoff"],
                                     source="local-sqlite:" + locator, test_version="matched-periods-v2"),
                        watermark=watermark)
        save(out / "metric.json", binding(source))
        save(out / "restored-metric.json", binding(restored))
        save(out / "stale-metric.json", dict(binding(source), watermark="0" * 64))
        save(out / "template.json", template)
        save(out / "empty.json", None)
        before = {p.name: digest(p) for p in (source, restored, *(out / f for f in ["rules.json", "metric.json", "restored-metric.json", "stale-metric.json", "template.json", "empty.json"]))}
        audit = []
        def request(label, args):
            assert start <= now() <= stop and label in allowed and label not in {row["label"] for row in audit}
            t0, clock = now(), monotonic()
            p = invoke(ENTRY, args)
            raw = out / (label + ".json")
            raw.write_bytes(p.stdout)
            if p.stderr:
                (out / (label + "-stderr.txt")).write_bytes(p.stderr)
            assert now() <= stop
            audit.append(dict(label=label, returned=p.returncode, began=t0.isoformat(), ended=now().isoformat(),
                              seconds=round(monotonic() - clock, 4), response_sha256=digest(raw)))

        calendar = fixture["calendar"]
        for label, database, catalog in [("productivity", source, "metric"), ("restore", restored, "restored-metric"),
                                         ("wrong-source", restored, "metric"), ("wrong-watermark", source, "stale-metric"),
                                         ("selected-template", source, "template"),
                                         ("empty-catalog", source, "empty")]:
            request(label, ["productivity", "--database", database, "--metric-catalog", out / (catalog + ".json"),
                            "--months", *calendar["months"], "--cutoff", calendar["cutoff"]])
        request("wrong-months", ["productivity", "--database", source, "--metric-catalog", out / "metric.json",
                                 "--months", "2028-01", calendar["months"][1], "--cutoff", calendar["cutoff"]])
        request("legacy-default", ["productivity", "--database", sample / "facts.sqlite",
                                   "--metric-catalog", sample / "metric.json"])
        for date in fixture["queries"]["rules_as_of"]:
            request(date, ["rules", "--corpus", out / "rules.json", "--department", fixture["queries"]["department"],
                           "--term", fixture["queries"]["term"], "--as-of", date])
        after = {name: digest(out / name) for name in before}
        assert before == after and len(audit) == len(allowed)
        save(out / "audit.json", dict(subject=fixture["scope"], opened=protocol["begins"], closed=now().isoformat(),
                                      source_before=before, source_after=after, product_files=len(files), events=audit,
                                      source_reads_only=True, external_model_charges=0,
                                      limits="Disposable reference data/identities; elapsed time is local wall time."))


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve() if len(sys.argv)>2 else REVISED)
