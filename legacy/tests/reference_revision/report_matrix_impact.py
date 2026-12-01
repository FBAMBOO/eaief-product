"""Measure selected report watermarks on each registered T03 and T-AC-10 key using the sealed product."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "evidence/reference-revision/20261130"
OUT = RUN / "report-impact-010"
INPUT = ROOT / ".runtime/verified"
SOURCE = INPUT / "E3/integration/evidence-report-q11/v1"
STANDARD = INPUT / "F11/tests/benchmark_manifest.example.json"
PRIOR = RUN / "release-impact-009/registered-keys-009.jsonl.gz"
CANDIDATE = RUN / "reference-product-010/EAIEF-REF.zip"
TEMP = Path(gettempdir())
TABLES = {
    "work_fact": "work_id,employee_id,work_date,work_mode,units",
    "time_fact": "time_id,employee_id,work_date,work_mode,hours",
    "employee_dim": "employee_id,team,valid_from,valid_until",
}
KEYS = ("task", "variant", "seed")


def read(path):
    return json.loads(path.read_bytes())


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def digest(raw):
    return sha256(raw).hexdigest()


def pin(path):
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": digest(path.read_bytes())}


def freeze(path, value):
    raw = encoded(value)
    if path.exists():
        assert path.read_bytes() == raw
    else:
        with path.open("xb") as stream:
            stream.write(raw)


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def backup(source, target):
    with closing(readonly(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def key_rows(path):
    with gzip.open(path, "rt", encoding="utf8") as stream:
        return {tuple(row[k] for k in KEYS): row for row in map(json.loads, stream)}


def source_watermark(path):
    with closing(readonly(path)) as source:
        tables = {name: source.execute("SELECT * FROM " + name + " ORDER BY rowid").fetchall() for name in TABLES}
    return digest(json.dumps(tables, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def actual_units(path):
    with closing(readonly(path)) as source:
        return source.execute("""
          SELECT substr(w.work_date,1,7),sum(w.units) FROM work_fact w JOIN employee_dim d
            ON d.employee_id=w.employee_id AND d.valid_from<=w.work_date AND w.work_date<d.valid_until
          WHERE d.team='A' AND w.work_mode='production' AND substr(w.work_date,9,2)<='20'
          GROUP BY 1 ORDER BY 1
        """).fetchall()


def historical_observations(keys):
    originals = {}
    for name in ("matrix", "matrix-concise"):
        base = ROOT / "evidence/isolated-development/20261130" / name
        with closing(readonly(base/"observations.sqlite")) as db:
            rows = db.execute("""SELECT task,variant,seed,status,request,response,observation FROM cells
                              WHERE task IN ('T03','T-AC-10')""")
            for task, variant, seed, status, req, resp, observed in rows:
                key = task, variant, seed
                assert key in keys and status == "observed"
                ob = json.loads(observed)
                assert ob["request_sha256"] == digest(req) and ob["response_sha256"] == digest(resp)
                originals.setdefault(key, {})[name] = {
                    "request": digest(req), "response": digest(resp), "observation": digest(observed)
                }
    assert set(originals) == set(keys) and all(len(v) == 2 for v in originals.values())
    return originals


def measure(home, temp, keys, originals):
    sys.path[:0] = [str(home), str(home/"src"), str(home/"tests/planning")]
    from adapters.analytics import LocalSource
    from adapters.engineering import EngineeringReports, WatermarkUnavailable
    from capability_fixture import planning_fixture

    authority = temp / "local-authority.sqlite"
    with closing(sqlite3.connect(authority)) as db, db:
        db.executescript((home / "adapters/engineering/policy.sql").read_text("utf8"))
        db.execute("INSERT INTO team_access VALUES('site_east','analyst','A','build')")
    original = temp / "baseline.sqlite"
    fixture = read(SOURCE/"source.json")
    with closing(sqlite3.connect(original)) as db, db:
        for name, columns in TABLES.items():
            db.execute(f"CREATE TABLE {name} ({columns})")
            db.executemany("INSERT INTO " + name + " VALUES(" + ",".join("?" for _ in columns.split(",")) + ")", fixture[name])
    assert actual_units(original) == [("2026-10",800), ("2026-11",350)]
    native_file = OUT / "bindings.sqlite"
    task = "report-f4-010"
    with planning_fixture(INPUT, TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin", temp/"plan", task=task) as env, closing(sqlite3.connect(native_file)) as db:
        plan = env["planner"].propose(env["context_ref"], "engineering", {})
        db.execute("""CREATE TABLE IF NOT EXISTS measurements(task TEXT,variant TEXT,seed INTEGER,delta INTEGER,
                    target_watermark TEXT,original_watermark TEXT,plan_digest TEXT,probes BLOB,
                    source_readbacks BLOB,old_observations BLOB,started TEXT,finished TEXT,
                    PRIMARY KEY(task,variant,seed))""")
        archive = OUT / "source-snapshots.zip"
        with ZipFile(archive,"a",ZIP_DEFLATED) as za:
            if "baseline.sqlite" not in za.namelist():
                za.write(original,"baseline.sqlite")
            for number,key in enumerate(keys,1):
                if db.execute("SELECT 1 FROM measurements WHERE task=? AND variant=? AND seed=?",key).fetchone():
                    continue
                begun = datetime.now(timezone.utc).isoformat()
                exact, mirror = temp/"current.sqlite", temp/"mirror.sqlite"
                backup(original, exact)
                with closing(sqlite3.connect(exact)) as source, source:
                    assert source.execute("UPDATE work_fact SET units=units+? WHERE work_id='2026-10-01:e1:w1'",(number,)).rowcount==1
                mark = source_watermark(exact)
                target = LocalSource("site_east","analyst","sim-a-reader","isolated/"+task,"sqlite",mirror,mark)
                fixed = replace(target,database=exact)
                wait = {"wait_seconds":2.0,"poll_seconds":0.01}
                nonwait = {"wait_seconds":0.01,"poll_seconds":0.005}
                modes = {"direct":nonwait,"wait":wait,"snapshot":dict(nonwait,snapshot=fixed),"no-snapshot":nonwait}
                api = EngineeringReports(env["planner"],INPUT,TEMP/"e3q11c/dbt/python.exe",Path(sys.executable),TEMP/"eaief_e2_reportviewer_packages",
                       TEMP/"eaief-e3-rdl-schema-1125",temp/"runner",authority,repository=plan["plan"]["repo_ref"],repository_path=temp,
                       base_commit=plan["plan"]["base_commit"],teams=["A"],sources=dict.fromkeys(modes,target),watermark_policies=modes)
                obs,readbacks={},{}
                for label in modes:
                    backup(exact if label=="direct" else original, mirror)
                    def on_probe(probe):
                        if label=="wait" and probe["state"]=="unknown":
                            backup(exact,mirror)
                    try:
                        selected, route = api.resolve_watermark(plan["reference"],label,on_probe=on_probe)
                    except WatermarkUnavailable as exc:
                        assert label=="no-snapshot"
                        route=exc.observation
                        assert route["state"]=="incomplete" and all(x["state"]=="unknown" for x in route["probes"])
                    else:
                        assert label!="no-snapshot"
                        assert route["state"]==("snapshot" if label=="snapshot" else "mirror")
                        assert selected.database==(exact if label=="snapshot" else mirror)
                        rows=actual_units(selected.database)
                        assert source_watermark(selected.database)==mark and rows==[("2026-10",800+number),("2026-11",350)]
                        readbacks[label]=rows
                    obs[label]=route
                    assert route["requested"]==mark
                    if label!="direct":
                        assert route["probes"][0]["state"]=="unknown" and route["probes"][0]["watermark"]==source_watermark(original)
                assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='image'").fetchone()
                with closing(readonly(api.ledger)) as releases:
                    assert all(releases.execute("SELECT count(*) FROM "+name).fetchone()[0]==0 for name in ("build","image","changes","active"))
                member=f"target-{number:02}.sqlite"
                if member in za.namelist():
                    assert digest(za.read(member))==digest(exact.read_bytes())
                else:
                    za.write(exact,member)
                db.execute("INSERT INTO measurements VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*key,number,mark,source_watermark(original),plan["digest"],encoded(obs),encoded(readbacks),encoded(originals[key]),begun,datetime.now(timezone.utc).isoformat()))
                db.commit()


def main():
    OUT.mkdir(exist_ok=True)
    target=read(STANDARD)
    keys=list(product(("T03","T-AC-10"),target["variants"],target["seeds"]))
    assert len(set(keys))==84
    assert pin(CANDIDATE)["sha256"]=="e9b1fa7efe9339cc37dcdb6dcc2bde015798c460fad4a62a278eca99b7526a2b"
    originals=historical_observations(keys)
    scope={"candidate":pin(CANDIDATE),"previous":pin(PRIOR),"source":[pin(SOURCE/"source.json"),pin(SOURCE/"A.tsv")],
       "registration":pin(STANDARD),"driver":pin(Path(__file__).resolve()),"scenarios":["direct","wait","snapshot","no-snapshot"],
       "key_order":keys,"oracle":"For 1-based index n in key order, team A production October=800+n, November=350. Each key uses a different physical target version. Reopen selected native bytes after each positive; no source selection on incomplete.",
       "budget":"Read-only routing; no release, delivery or model calls. Wait positive up to 2s at 10ms. Snapshot and incomplete after 10ms at 5ms. Original requests retained, no new formal score."}
    freeze(OUT/"scope.json",scope)
    with TemporaryDirectory(prefix="qa-report-010-",ignore_cleanup_errors=True) as folder:
        temp=Path(folder).resolve()
        home=temp/"package"
        with ZipFile(CANDIDATE) as z:
            for name,h in json.loads(z.read("inventory.json")).items():
                dest=(home/name).resolve()
                raw=z.read(name)
                assert dest.is_relative_to(home) and digest(raw)==h
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(raw)
        measure(home,temp,keys,originals)
    with closing(readonly(OUT/"bindings.sqlite")) as db:
        observed={(t,v,s) for t,v,s in db.execute("SELECT task,variant,seed FROM measurements")}
    assert observed==set(keys)
    prior=key_rows(PRIOR); raw=pin(OUT/"bindings.sqlite")
    rows=[dict(zip(KEYS,k),prior_key_sha256=digest(encoded(v)),native_database=raw["sha256"] if k in observed else None) for k,v in prior.items()]
    assert len(rows)==1008
    dest=OUT/"registered-keys-010.jsonl.gz"
    with dest.open("xb") as handle, gzip.GzipFile(filename="",fileobj=handle,mode="wb",mtime=0) as stream:
        for row in rows:stream.write(json.dumps(row,sort_keys=True,separators=(",",":")).encode()+b"\n")
    freeze(OUT/"impact.json",{"candidate":pin(CANDIDATE),"scope":pin(OUT/"scope.json"),"index":pin(dest),
         "source_snapshots":pin(OUT/"source-snapshots.zip"),"raw":raw,"registered_keys":1008,"new_report_keys":84,
         "watermark_calls":336,"native_positive_readbacks":252,"closed_without_exact_source":84,"retained_prior_only":924,
         "linked_original_model_calls":168,"new_model_calls":0,"formal_business_scores":0,"scope_boundary":"Per-key engineering watermark routing and physical source readback. Full report build, rendering, rollback and delivery use their own reference trial."})
    print(pin(OUT/"impact.json"))


if __name__=="__main__":
    main()

