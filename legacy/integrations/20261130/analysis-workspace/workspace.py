"""Local synthetic analysis CLI with source-bound, parameterized calendar periods."""
import argparse
from contextlib import closing, nullcontext
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import analysis
import query_evidence
from adapters.analytics.periods import independently_group, month_pair

SHAPE = {"work_fact":["work_id","employee_id","work_date","work_mode","units"],
         "time_fact":["time_id","employee_id","work_date","work_mode","hours"],
         "employee_dim":["employee_id","team","valid_from","valid_until"]}


def source_snapshot(conn):
    source={}
    for table,columns in SHAPE.items():
        item=conn.execute("SELECT type FROM sqlite_schema WHERE name=?",(table,)).fetchone()
        if item!=("table",) or [r[1] for r in conn.execute("PRAGMA table_info("+table+")")]!=columns:
            raise ValueError("Unexpected physical source table or column shape")
        source[table]=conn.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall()
    raw=json.dumps(source,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return source,sha256(raw).hexdigest()


def period_binding(database, months, cutoff):
    """Identify a single operator-selected local source and period before opening the file."""
    path = database.resolve()
    if path.anchor.startswith("\\\\"):
        raise ValueError("The reference workspace requires a local SQLite source")
    locator = os.path.normcase(str(path)).encode("utf8")
    return dict(analysis.METRIC, months=list(months), cutoff=cutoff,
                source="local-sqlite:" + sha256(locator).hexdigest(), test_version="matched-periods-v2")


def query_periods(database,definition,months,cutoff,*,authorization=None,evidence_store=None):
    month_pair(months,cutoff)
    profile = period_binding(database, months, cutoff)
    expected_watermark = None
    if definition != analysis.METRIC:
        # A pre-bound catalog is authoritative. It cannot be used as an open-ended sample template.
        if not isinstance(definition, dict) or set(definition) != {"profile", "watermark"}:
            return dict(state="blocked", gap="metric-definition")
        if definition["profile"] != profile:
            return dict(state="blocked", gap="metric-scope")
        expected_watermark = definition["watermark"]
        if not isinstance(expected_watermark, str) or len(expected_watermark) != 64 or any(
            char not in "0123456789abcdef" for char in expected_watermark
        ):
            return dict(state="blocked", gap="metric-watermark")
    registered = profile if expected_watermark is None else dict(profile, watermark=expected_watermark)
    template=analysis.INPUTS/"F11/input_v1/pilot/query_sqlite.sql"
    sql=template.read_bytes()
    template_sha=sha256(sql).hexdigest()
    if template_sha!="cbbc967e088a758e90f2bb73c2a433a9da160daebef37931ea11528a997674a4":
        raise ValueError("Registered SQL template differs")
    task="selected-period-analysis"
    def authorize(catalog):
        return catalog.evaluate(task,**analysis.QUALIFIERS,as_of=8,known_at=30)
    with TemporaryDirectory(prefix="eaief-period-read-",ignore_cleanup_errors=True) as temp:
        home=Path(temp)
        registry=(analysis.metric_catalog(home/"catalog",registered,expected=registered) if authorization is None
                  else nullcontext((authorization,None,None)))
        with registry as (catalog,_,_):
            grant=authorize(catalog)
            if (catalog.session!=("site_east","analyst") or grant["status"]!="candidate" or
                    grant.get("value")!=registered):
                return dict(state="blocked",gap="metric-definition")
            with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                data,watermark=source_snapshot(db)
                if expected_watermark is not None and watermark != expected_watermark:
                    return dict(state="blocked", gap="metric-watermark")
                params=dict(registered,role="sim-a-reader",watermark=watermark)
                with analysis.planning_fixture(analysis.INPUTS,analysis.PG,home/"query",task=task,query_parameters=params) as env:
                    planner=env["planner"]
                    plan=planner.propose(env["context_ref"],"query",params)
                    opened=planner.reopen(plan["reference"])
                    content=opened["plan"]
                    with planner.contexts.catalog.registry._session() as (_,session):
                        actor=tuple(session[:2])
                    if (actor!=("site_east","analyst") or content["parameter_values"]!=params or opened["kind"]!="query"
                            or content["read_only"] is not True or content["scope"]["environment"]!="SIM"
                            or content["scope"]["domains"]!=["isolated/"+task] or content["scope"]["purpose"]!="analysis"
                            or authorize(catalog)["roots"]!=grant["roots"]):
                        raise PermissionError("The current plan and registered synthetic source are required")
                    expected=independently_group(data,months,cutoff)
                    parameters=dict(m1=months[0],m2=months[1],cutoff=cutoff)
                    deadline=monotonic()+content["timeout_ms"]/1000
                    db.set_progress_handler(lambda:int(monotonic()>=deadline),100)
                    rows=[list(r) for r in db.execute(sql.decode("utf8"),parameters).fetchmany(content["max_rows"]+1)]
                    db.set_progress_handler(None,0)
                    if (len(rows)>content["max_rows"] or len(rows)!=len(expected) or any(a[:2]!=b[:2] or
                            any(not math.isclose(x,y,rel_tol=1e-12,abs_tol=1e-12) for x,y in zip(a[2:],b[2:]))
                            for a,b in zip(rows,expected))):
                        raise ValueError("Independent keyed reconciliation failed")
                    conclusion=analysis.productivity(rows,months)
                    query=dict(sql_sha256=template_sha,parameters=parameters,rows=rows,
                               watermark=watermark,independent_keyed=expected)
                    evidence=query_evidence.capture(planner,env["context_ref"],opened,params,grant,data,SHAPE,sql,query,catalog)
                    db.rollback()
                    db.execute("BEGIN")
                    if (source_snapshot(db)[1]!=watermark or authorize(catalog)["roots"]!=grant["roots"] or
                            planner.reopen(plan["reference"])["digest"]!=opened["digest"]):
                        raise PermissionError("Source, plan or registered metric changed before delivery")
                    receipt=query_evidence.archive(evidence_store or query_evidence.default_store(),evidence)
                    return dict(state="ok",analysis=conclusion,query=query,metric_roots=grant["roots"],
                                metric_profile=grant["value"],reference=plan["reference"],plan_digest=opened["digest"],
                                context=env["context_ref"],execution_evidence=receipt)


def main():
    if len(sys.argv)>1 and sys.argv[1]=="productivity-evidence":
        parser=argparse.ArgumentParser(description="Read an immutable analysis receipt from the local operator archive.")
        parser.add_argument("sha256")
        parser.add_argument("--evidence-store",type=Path,default=query_evidence.default_store())
        args=parser.parse_args(sys.argv[2:])
        return query_evidence.reopen(args.evidence_store,args.sha256)
    if len(sys.argv)>1 and sys.argv[1]=="advice":
        from advice import main as recommend
        try:
            response=recommend(sys.argv[2:])
        except ValueError as exc:
            return dict(state="invalid_request",reason=str(exc))
        state="ok" if response["final"]["status"]=="cited" else "pending_verification"
        return dict(state=state,**response)
    if len(sys.argv)<2 or sys.argv[1]!="productivity" or not any(t=="--months" or t.startswith("--months=") for t in sys.argv[2:]):
        return analysis.main()
    parser=argparse.ArgumentParser(description="Read matched periods in a registered local synthetic SQLite source.")
    parser.add_argument("command",choices=["productivity"])
    parser.add_argument("--database",type=Path,required=True)
    parser.add_argument("--metric-catalog",type=Path,required=True)
    parser.add_argument("--months",nargs=2,required=True)
    parser.add_argument("--cutoff",type=int,default=20)
    parser.add_argument("--evidence-store",type=Path)
    args=parser.parse_args()
    try:
        return query_periods(args.database,json.loads(args.metric_catalog.read_bytes()),args.months,args.cutoff,
                             evidence_store=args.evidence_store)
    except (ValueError,sqlite3.DatabaseError,PermissionError,OSError) as exc:
        return dict(state="gap",reason=str(exc),rows=[])


if __name__=="__main__":
    outcome=main()
    print(json.dumps(outcome,ensure_ascii=False,indent=2,allow_nan=False))
    if outcome.get("state","ok")!="ok" or outcome.get("status")=="unresolved":
        raise SystemExit(2)
