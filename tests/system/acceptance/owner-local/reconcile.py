"""Reconcile AC09/AC10 on the same two synthetic sources, then publish and restore the local report."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import gettempdir, TemporaryDirectory
from time import time
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tests/engineering"),
                str(ROOT / "integrations/20261130/analysis-workspace")]
import analysis
from adapters.analytics import LocalSource, METRIC
from adapters.engineering import EngineeringReports
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from reports import DATA
import rfc8785

TEMP = Path(gettempdir())
NATIVE = TEMP / "e3q11c/dbt/python.exe"
TENANT = "site_east"
TASK = "owner-local-reconciliation"
MONTHS = ["2026-10", "2026-11"]

# Hand-calculated expected manager/day values, separately declared from the physical facts and SQL.
GOLD = [
    ["2026-10-19", "A", 6, 2], ["2026-10-19", "B", 4, 1], ["2026-10-20", "A", 3, 1.5],
    ["2026-11-19", "A", 7, 2], ["2026-11-19", "B", 8, 1],
    ["2026-11-20", "A", 4, 1], ["2026-11-20", "B", 3, 2],
]
CORRECTED = GOLD[:3] + [["2026-11-19", "B", 15, 3], ["2026-11-20", "A", 4, 1],
                         ["2026-11-20", "B", 6, 2.5]]


def save(file, obj):
    file.write_bytes((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


def dataset(rev):
    corrected = rev == "v2"
    cut = "2026-11-19" if corrected else "2026-11-20"
    dimensions = [["sim-x", "A", "2020-01-01", cut], ["sim-x", "B", cut, "2030-01-01"],
                  ["sim-y", "B", "2020-01-01", "2030-01-01"], ["sim-z", "A", "2020-01-01", "2030-01-01"]]
    facts = [
        ("10-19", "sim-x", [1, 5], [.25, 1.75]), ("10-19", "sim-y", [4], [1]),
        ("10-20", "sim-z", [3], [1.5]), ("11-19", "sim-x", [7], [2]), ("11-19", "sim-y", [8], [1]),
        ("11-20", "sim-x", [5 if corrected else 2], [1 if corrected else .5]),
        ("11-20", "sim-y", [1], [1.5]), ("11-20", "sim-z", [4], [1]),
        ("11-21", "sim-z", [240], [10]),
    ]
    rows = {"employee_dim": dimensions, "work_fact": [], "time_fact": []}
    for day, employee, units, hours in facts:
        for table, values in (("work_fact", units), ("time_fact", hours)):
            for index, val in enumerate(values):
                rows[table].append([f"{table}/{day}/{employee}/{index}", employee, "2026-" + day, "production", val])
    for table, value in (("work_fact", 120), ("time_fact", 9)):
        rows[table].append([table + "/training", "sim-y", "2026-10-19", "training", value])
    return rows


def create_source(work, rev):
    rows = dataset(rev)
    filename = work / (rev + ".sqlite")
    with closing(sqlite3.connect(filename)) as db, db:
        for table, shape in DATA.items():
            db.execute("CREATE TABLE " + table + "(" + shape + ")")
            db.executemany("INSERT INTO " + table + " VALUES(" + ",".join("?" for _ in shape.split(",")) + ")", rows[table])
    watermark = analysis.snapshot(filename)
    return LocalSource(TENANT, "analyst", "sim-a-reader", "isolated/" + TASK, "sqlite", filename, watermark)


def productivity(database, metric, expected_code):
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", ROOT / "integrations/20261130/analysis-workspace/workspace.py",
                           "productivity", "--database", database, "--metric-catalog", metric, "--months", *MONTHS, "--cutoff", "20"],
                          capture_output=True, timeout=150)
    if proc.returncode != expected_code:
        raise RuntimeError((proc.returncode, proc.stdout[-1500:], proc.stderr[-1500:]))
    return json.loads(proc.stdout)


def run(out, validator):
    out.mkdir(parents=True, exist_ok=False)
    start = datetime.now(timezone.utc).isoformat()
    with TemporaryDirectory(prefix="eaief-owner-local-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        sources = {rev: create_source(work, rev) for rev in ("v1", "v2")}
        metric = work / "metric.json"
        save(metric, METRIC)
        gold = {"v1": GOLD, "v2": CORRECTED}
        save(out / "gold.json", gold)
        for rev, src in sources.items():
            answer = productivity(src.database, metric, 0)
            assert answer["state"] == "ok" and answer["query"]["watermark"] == src.watermark
            monthly = defaultdict(lambda: [0, 0])
            for day, team, units, hours in gold[rev]:
                cell = monthly[day[:7], team]
                cell[0] += units
                cell[1] += hours
            assert answer["query"]["rows"] == [[*key, u, h, u/h] for key, (u, h) in sorted(monthly.items())]
            save(out / (rev + "-analysis.json"), answer)
        errors = {}
        for case, change, expected in (
            ("zero-hours", "UPDATE time_fact SET hours=0 WHERE employee_id='sim-y' AND work_date='2026-11-20'", "positive production denominator"),
            ("missing-day", "DELETE FROM time_fact WHERE employee_id='sim-y' AND work_date='2026-11-20'", "Missing matched employee-day"),
            ("ambiguous-assignment", "INSERT INTO employee_dim VALUES('sim-y','A','2026-11-20','2026-11-21')", "No unique effective team"),
        ):
            modified = work / (case + ".sqlite")
            shutil.copyfile(sources["v1"].database, modified)
            with closing(sqlite3.connect(modified)) as db, db:
                db.execute(change)
            answer = productivity(modified, metric, 2)
            assert answer["state"] == "gap" and answer["rows"] == [] and expected in answer["reason"]
            errors[case] = answer
        save(out / "data-gaps.json", errors)
        checkout = work / "checkout"
        bundle = ROOT / "evidence/W08-T02/attempt-003/source-base.bundle"
        subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "-q", str(bundle), str(checkout)], check=True)
        base = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
        policy = work / "policy.sqlite"
        keys = {role: Ed25519PrivateKey.generate() for role in ("ci", "release")}
        with closing(sqlite3.connect(policy)) as db, db:
            db.executescript((ROOT / "adapters/engineering/policy.sql").read_text())
            db.executemany("INSERT INTO role_key VALUES(?,?,?)", [(TENANT, r, k.public_key().public_bytes_raw()) for r, k in keys.items()])
            for team in ("A", "B"):
                for method in ("build", "publish", "read"):
                    db.execute("INSERT INTO team_access VALUES(?,?,?,?)", (TENANT, "analyst", team, method))
        from capability_fixture import planning_fixture
        with planning_fixture(analysis.INPUTS, analysis.PG, work / "planning", task=TASK, profile_change={"base_commit": base}) as env:
            packet = env["planner"].propose(env["context_ref"], "engineering", {})
            ref = packet["reference"]
            port = EngineeringReports(env["planner"], analysis.INPUTS, NATIVE, validator, TEMP / "eaief_e2_reportviewer_packages",
                TEMP / "eaief-e3-rdl-schema-1125", work / "ci", policy, repository=packet["plan"]["repo_ref"],
                repository_path=checkout, base_commit=base, sources=sources)
            build = port.build(ref)
            material = build["folder"]
            for rev in sources:
                observation = material / "observations" / rev
                daily = json.loads(subprocess.check_output([NATIVE, "-I", "-B", HERE / "read_daily.py", observation], timeout=60))
                assert daily == gold[rev]
                save(out / (rev + "-manager-day.json"), daily)
            saved = []
            def sign(rev, previous, verb, start, end):
                body = dict(tenant=TENANT, team="A", plan_sha256=packet["digest"], build=build["id"],
                            watermark=rev, previous=previous, verb=verb, start=start, end=end)
                canonical = rfc8785.dumps(body)
                return body, keys["ci"].sign(canonical), keys["release"].sign(canonical)
            def target():
                with closing(sqlite3.connect(port.ledger.as_uri()+"?mode=ro", uri=True)) as db:
                    return dict(active=db.execute("SELECT team,id FROM active ORDER BY team").fetchall(),
                                events=db.execute("SELECT prior,next,verb FROM changes ORDER BY seq").fetchall())
            now = int(time())
            empty = target()
            try:
                port.change(ref, *sign("v1", None, "deploy", now-60, now-10))
            except PermissionError as exc:
                assert str(exc) == "Closed release window" and target() == empty
                saved.append(dict(check="expired synthetic release window", reason=str(exc), before=empty, after=target()))
            else:
                raise AssertionError("Expired window accepted")
            previous = None
            for i, (rev, verb) in enumerate([("v1","deploy"), ("v2","deploy"), ("v1","rollback")], 1):
                request = sign(rev, previous, verb, now-2, now+600)
                current = port.change(ref, *request)
                state = target()
                assert port.change(ref, *request) == current and target() == state
                content = port.readback(ref, "A", rev)
                disk = material / build["manifest"]["outputs"][rev+"/A"]["path"]
                assert content == disk.read_bytes() and len(state["events"]) == i
                saved.append(dict(check=verb, revision=rev, active=current, workbook=pin(disk), journal=state, retry_effects=0))
                previous = current
            assert saved[1]["workbook"] == saved[3]["workbook"] != saved[2]["workbook"]
            save(out / "release-readback.json", saved)
            save(out / "build.json", build["manifest"])
            with ZipFile(out / "ci.zip", "x", compression=ZIP_DEFLATED) as z:
                for path in material.rglob("*"):
                    if path.is_file():
                        z.write(path, path.relative_to(material).as_posix())
                z.write(port.ledger, "release-journal.sqlite")
                z.write(policy, "synthetic-public-keys.sqlite")
    save(out / "manifest.json", dict(started_at=start, ended_at=datetime.now(timezone.utc).isoformat(),
         producer="Codex /root/casework", environment="LOCAL_SIM", cases=["T-AC09-P","T-AC10-P","T-AC10-N","T-AC10-R"],
         coverage="Two controlled synthetic manager assignments and fact watermarks; three data-quality gaps; keyed native dbt reports, expired-window refusal, two local activations and one exact rollback with retries.",
         residual="Actual employee mappings, manager/day counter-evidence, enterprise identity, host CI, Fabric/SSRS release and real target audit still require site evidence. No enterprise acceptance or human signature.",
         code={p.relative_to(ROOT).as_posix():pin(p) for p in (HERE / "reconcile.py", HERE / "read_daily.py")},
         source_watermarks={rev:src.watermark for rev,src in sources.items()},
         build_id=build["id"], raw={p.name:pin(p) for p in sorted(out.iterdir()) if p.is_file()}))
    print(out / "manifest.json")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
