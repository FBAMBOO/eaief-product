"""Read user-supplied synthetic facts or rules in the isolated EAIEF analysis workspace."""
import argparse
from contextlib import closing, contextmanager
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import gettempdir, TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CASES = HERE.parent / "analysis-cases"
sys.path[:0] = [str(CASES), str(ROOT), str(ROOT/"src"), *[str(ROOT/"tests"/n) for n in
                ("planning","knowledge","context","registry","catalog")]]
from adapters.analytics import ASSETS, METRIC, LocalSource, SemanticQueries
from authority_fixture import NativeKnowledge, SCOPE
from business import answer_rules, productivity
from capability_fixture import encoded, planning_fixture
from eaief.catalog import Catalog
from eaief.relations import Relations
from source_fixture import claim, provision, publish

INPUTS = ROOT/".runtime/verified"
TEMP = Path(gettempdir())
PG = TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
NATIVE = TEMP/"e3q11a/dbt/python.exe"
QUALIFIERS = dict(name=METRIC["metric"], unit=METRIC["unit"], grain=METRIC["grain"], domain="Operations")


def snapshot(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        physical = {t:db.execute("SELECT * FROM "+t+" ORDER BY rowid").fetchall() for t in ASSETS}
    return sha256(json.dumps(physical,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


@contextmanager
def metric_catalog(home, definition, ontology=None, *, expected=METRIC):
    """Open a disposable local source catalog, with a distinct analyst and observation connection."""
    home.mkdir(parents=True)
    os.environ["PATH"] = str(PG)+os.pathsep+os.environ["PATH"]
    with provision(ROOT, INPUTS, PG, home, mappings={"claim":"relation"}) as (clients, admin, observer, _):
        registry, store, refs = clients["site_east"]
        native = Catalog(store,registry,refs["file"])
        relations = Relations({"file":native}, home/"links.sqlite","none",ontology)
        try:
            if definition is not None:
                if definition != expected:
                    raise ValueError("Unregistered metric definition")
                body = dict(**QUALIFIERS, identity={"namespace":"source-local","id":"SIM-metric"}, value=definition)
                entry = claim(body,1,1,end=40,field="claim")
                del entry["known_until"]
                publish(admin,"site_east","file","metric-catalog",entry)
                relations.observe("file","metric-catalog",1)
            yield relations,admin,observer
        finally:
            relations.close()


def query_source(authorization, database, cutoff, home, task, *, validation=None):
    """Resolve a current metric and execute its scoped read through M07 with the approved SIM contract."""
    if type(cutoff) is not int or not 1 <= cutoff <= 20:
        raise ValueError("The registered synthetic profile allows cutoff days 1–20")
    def current():
        return authorization.evaluate(task,**QUALIFIERS,as_of=8,known_at=30)
    resolved = current()
    if resolved["status"] != "candidate" or resolved["value"] != METRIC:
        return dict(state="blocked",gap="metric-definition",metric_observation=resolved)
    pin = snapshot(database)
    params = dict(METRIC, cutoff=cutoff, role="sim-a-reader", watermark=pin)
    with planning_fixture(INPUTS, PG, home, task=task, query_parameters=params) as env:
        plan = env["planner"].propose(env["context_ref"],"query",params)
        source = LocalSource("site_east","analyst",params["role"],"isolated/"+task,"sqlite",database,pin)
        if current()["roots"] != resolved["roots"]:
            raise PermissionError("Metric grant changed before execution")
        answer = SemanticQueries(env["planner"],INPUTS,NATIVE,[source]).execute(plan["reference"])
        if current()["roots"] != resolved["roots"]:
            raise PermissionError("Metric grant changed before delivery")
        result = dict(state=answer["status"], metric_observation=resolved, query=answer,
                      context_ref=env["context_ref"], plan_ref=plan["reference"])
        if answer["status"] == "ok":
            if validation:
                result["validation"] = validation(env,plan,answer)
                if result["validation"]["validation"]["validation"]["status"] != "pass":
                    result["state"] = "reconciliation_failed"
                    return result
            result["analysis"] = productivity(answer["rows"],params["months"])
        return result


def rules(corpus, query, home):
    native = NativeKnowledge(home,tenants=["site_east"])
    def service(role):
        return native.service(INPUTS,role,"site_east")
    refs = []
    for key,body in corpus["documents"].items():
        meta,raw,val,approval = native.content("site_east",key,1,text=encoded(body).decode())
        service("author").feedback(meta,raw)
        for role,rev,state,proof in (("verifier",2,"verified",val),("business_approver",3,"accepted",approval),
                                     ("publisher",4,"active",None)):
            service(role).transition(key,1,rev,state,proof_ref=proof)
        refs.append((key,1))
    return answer_rules(service("reader"),refs,SCOPE,**query)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True,dest="command")
    seed = commands.add_parser("example", help="Create fresh isolated example inputs")
    seed.add_argument("directory",type=Path)
    measure = commands.add_parser("productivity", help="Compare two matched periods in a local SQLite source")
    measure.add_argument("--database",required=True,type=Path)
    measure.add_argument("--metric-catalog",required=True,type=Path)
    measure.add_argument("--cutoff",type=int,default=20)
    decompose = commands.add_parser("decompose", help="Decompose matched, keyed synthetic rows from two calendar months")
    decompose.add_argument("--observations", required=True, type=Path)
    policy = commands.add_parser("rules",help="Read cited rules by department, term and effective date")
    policy.add_argument("--corpus",required=True,type=Path)
    for field in ("department","term","as-of"):
        policy.add_argument("--"+field,required=True)
    args = parser.parse_args()
    if args.command == "decompose":
        raw = args.observations.read_bytes()
        record = json.loads(raw)
        months = record["months"]
        if len(months)!=2 or any(date.fromisoformat(m+"-01").isoformat()[:7]!=m for m in months):
            raise ValueError("Supply two calendar months in YYYY-MM format")
        return dict(state="ok",source_sha256=sha256(raw).hexdigest(),
                    input_type="provided monthly team observations",analysis=productivity(record["rows"],months))
    if args.command == "example":
        args.directory.mkdir(parents=True,exist_ok=False)
        make = runpy.run_path(str(INPUTS/"F11/input_v1/pilot/fixture.py"))["make_db"]
        with closing(make()) as src, closing(sqlite3.connect(args.directory/"facts.sqlite")) as db:
            src.backup(db)
        (args.directory/"metric.json").write_bytes(json.dumps(METRIC,indent=2).encode())
        (args.directory/"rules.json").write_bytes((CASES/"rules.json").read_bytes())
        return dict(directory=str(args.directory.resolve()))
    with TemporaryDirectory(prefix="eaief-read-analysis-",ignore_cleanup_errors=True) as folder:
        home=Path(folder)
        if args.command == "rules":
            result=rules(json.loads(args.corpus.read_bytes()),
                         dict(department=args.department,term=args.term,as_of=args.as_of),home)
        else:
            with metric_catalog(home/"catalog",json.loads(args.metric_catalog.read_bytes())) as (auth,_,_):
                result=query_source(auth,args.database.resolve(),args.cutoff,home/"query","local-efficiency")
        return result


if __name__ == "__main__":
    result=main()
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    if result.get("state","ok")!="ok" or result.get("status")=="unresolved":
        raise SystemExit(2)
