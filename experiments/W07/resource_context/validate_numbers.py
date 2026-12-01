"""Use the existing M07 query and M09 validator on three numeric measures per resource alternative."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory, gettempdir

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT/"tests/validation"), str(ROOT/"tests/planning")]
from capability_fixture import planning_fixture
from validation_fixture import validation_fixture


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path,value):
    path.write_bytes((json.dumps(value, ensure_ascii=False, indent=2)+"\n").encode())


def run(output):
    output.mkdir(parents=True, exist_ok=False)
    inputs = ROOT / ".runtime/verified"
    pg = Path(gettempdir()) / "eaief-dev-51fad9a6/core-pg/pgsql/bin"
    actual = ROOT / "evidence/W12-T08/retest-20261126/attempt-001"
    oracle = ROOT / "tests/system/cases/CASE-04/oracle"
    if digest(actual/"manifest.json") != "8aba28b8efebb4b71da9f3803df2cf53d55accdaebe4538e23796e93a3e63c91":
        raise ValueError("Expected the immutable observed CAP-04 artifact")
    lock = json.loads((actual/"manifest.json").read_bytes())
    if digest(actual/"observations.json") != lock["evidence"]["observations.json"]:
        raise ValueError("Original U05 readback changed")
    if digest(oracle/"expected.json") != "c9751abf9c4a0b81124a0229654a9343d6ecf2716ed3fd3f6a8b0d2278f69382":
        raise ValueError("Independent keyed gold changed")
    raw = (oracle/"source.json").read_bytes()
    source_digest = sha256(raw).hexdigest()
    initial = json.loads((actual/"observations.json").read_bytes())["normal"]
    if initial["source_sha256"] != source_digest or initial["comparison"]["source_sha256"] != source_digest:
        raise ValueError("Native source and published comparison differ")
    # M09's frozen keyed port requires a calendar key. This constant marks the research run only.
    marker = "2026-11"
    def rows(options):
        return [[marker,k,v["cost"],v["extra_capacity"],v["remaining_unmet"]] for k,v in sorted(options.items())]
    expected = rows(json.loads((oracle/"expected.json").read_bytes())["options"])
    artifact = rows(initial["comparison"]["options"])
    with TemporaryDirectory(prefix="eaief-resource-m09-",ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        source = work/"source.sqlite"
        with closing(sqlite3.connect(source)) as origin, origin:
            origin.execute("CREATE TABLE original(task TEXT PRIMARY KEY, body BLOB NOT NULL) STRICT")
            origin.execute("INSERT INTO original VALUES(?,?)", ("CASE-04",raw))
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as observer:
            readback = [list(row) for row in observer.execute("""
                SELECT ?, x.value->>'id',
                       (x.value->>'units')*(x.value->>'unit_cost'), (x.value->>'units')*(x.value->>'unit_capacity'),
                       max(0,json_extract(o.body,'$.baseline.demand')-json_extract(o.body,'$.baseline.capacity')
                             -(x.value->>'units')*(x.value->>'unit_capacity'))
                FROM original o, json_each(CAST(o.body AS TEXT),'$.options') x WHERE o.task=? ORDER BY x.value->>'id'
                """,(marker,"CASE-04"))]
        params=dict(metric="cap04-resource-measures",grain="alternative",cutoff=26,watermark=source_digest,test_version="CAP04-readback/v1")
        def read_only(docs):
            del docs["capability-build"],docs["capability-ask-action"]
        resources=[dict(tenant="site_east",kind="source",id=source_digest,revision=1)]
        with planning_fixture(inputs,pg,work/"planning",task="CASE-04",query_parameters=params,
                              profile_change={"asset_refs":resources,"max_nodes":2},changes=read_only) as env:
            proposal=env["planner"].propose(env["context_ref"],"query",params)
            if proposal["plan"]["asset_refs"]!=resources or proposal["plan"]["read_only"] is not True:
                raise ValueError("Resource query scope changed")
            with validation_fixture(inputs,pg,work/"validator",planning=(env,proposal)) as config:
                def examine(name,witness,omit=()):
                    ref,claim,observed=config["register"](name,gold=expected,artifact_rows=artifact,readback_rows=witness,omit=omit)
                    result=config["validator"].evaluate(ref)
                    if result != config["validator"].reopen(result["reference"]):
                        raise ValueError("Independent native validation could not be reopened")
                    return dict(subject=ref,claim=claim,witness=observed if not omit else None,result=result)
                changed=deepcopy(readback)
                changed[0][4]+=1
                cases={"exact":examine("CAP04-source-exact",readback),"difference":examine("CAP04-source-difference",changed),
                       "missing":examine("CAP04-source-absent",[],("readback",))}
                for key,status in (("exact","pass"),("difference","fail"),("missing","inconclusive")):
                    if cases[key]["result"]["validation"]["status"] != status:
                        raise AssertionError((key,cases[key]["result"]["validation"]))
                write(output/"native.json",dict(plan=proposal,original_gold=expected,observed_U05=artifact,SQL_readback=readback,cases=cases))
                for name in ("authority","observation"):
                    src=config[name]
                    files=sorted(src.glob("*.sqlite")) if src.is_dir() else [src]
                    for file in files:
                        target=output/(name+"-"+file.name)
                        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as db,closing(sqlite3.connect(target)) as dest:
                            db.backup(dest)
    manifest=dict(node_id="W12-T08",producer_id="Codex /root/platform",at=datetime.now(timezone.utc).isoformat(),
        operation="Qualify existing M09 on the three keyed numeric CAP-04 measures, with the query profile bound to the exact approved synthetic source",
        results=["pass","fail","inconclusive"],bounds="SIM extraction of two alternatives. Month is a fixed protocol label. M09 verifies the 3 quantities only. It does not verify causal inference, authority, or staff fairness.",
        case04_subject=digest(actual/"manifest.json"),source_sha256=source_digest,code_sha256=digest(Path(__file__)),
        artifacts={f.name:digest(f) for f in sorted(output.iterdir()) if f.is_file()})
    write(output/"manifest.json",manifest)
    print(digest(output/"manifest.json"))


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
