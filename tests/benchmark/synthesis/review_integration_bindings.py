"""Independent reconstruction of three business benchmark shards from the frozen sources."""
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from zipfile import ZipFile

from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[3]
EVID=ROOT/"evidence/isolated-development/20261130"
SPEC=ROOT/".runtime/verified"
DIRS=dict(T03="matrix-T03-001",T04="matrix-T04-003",T06="matrix-T06-002")


def sha(raw):
    return sha256(raw).hexdigest()


def wire(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()


def check_shard(t, directory):
    folder=EVID/"integration"/directory
    manifest=folder/"manifest.json"
    pack=json.loads(manifest.read_bytes())
    rows=pack["rows"]
    keys={(t,r["variant"],r["seed"]) for r in rows}
    inventory=SPEC/"E1/labs/evaluation/evidence/product_matrix/inventory.jsonl"
    wanted={(r["task"],r["variant"],r["seed"]) for line in inventory.read_bytes().splitlines() if (r:=json.loads(line))["task"]==t}
    assert keys==wanted and len(keys)==len(rows)==42 and pack["task"]==t and pack["formal_acceptance"] is None
    for name in ("matrix","matrix-concise"):
        database=EVID/name/"observations.sqlite"
        with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True)) as observed:
            for row in rows:
                key=(t,row["variant"],row["seed"])
                assert row["cell"]==sha(wire(key))
                req,res,obs=observed.execute("SELECT request,response,observation FROM cells WHERE task=? AND variant=? AND seed=?",key).fetchone()
                original=row["drafts"][name]
                assert sha(req)==original["request"] and sha(res)==original["response"]
                assert original["retrieved_source_pins"]==json.loads(obs)["source_pins"]
    if t=="T03":
        origin=ROOT/"evidence/W12-T07/attempt-003/deliverable"
        source=(origin/"observations/v1/source.json").read_bytes()
        data=json.loads(source)
        compiled=json.loads((origin/"observations/v1/manifest.json").read_bytes())
        code,=(n["compiled_code"] for n in compiled["nodes"].values() if n["resource_type"]=="model")
        periods=defaultdict(int)
        grain=set()
        for key,employee,day,mode,value in data["work_fact"]:
            if mode=="production" and day[:7] in ("2026-10","2026-11") and int(day[-2:])<=20:
                team,=(name for emp,name,start,end in data["employee_dim"] if emp==employee and start<=day<end)
                periods[(team,day[:7])]+=value
                grain.add((employee,day))
        with ZipFile(folder/"workbooks.zip") as reports:
            assert len(reports.namelist())==len(rows) and not reports.testzip()
            for row in rows:
                raw=reports.read(row["artifact"])
                assert sha(raw)==row["workbook_sha256"] and row["native_rows"]==len(grain)
                assert row["source_watermark"]==sha(source) and row["compiled_sql_sha256"]==sha(code.encode())
                assert row["rdl_sha256"]==sha((origin/"reports/team.rdl").read_bytes())
                team=row["team"]
                expected=[[m,q] for (g,m),q in sorted(periods.items()) if g==team]
                with closing(load_workbook(BytesIO(raw),read_only=True,data_only=True)) as book:
                    actual=[[v for v in r if v is not None] for r in book.active.values]
                header=f"Team {team} | Count {len(expected)} | Total {sum(x[1] for x in expected)}"
                assert [r for r in actual if r]==[[header],*expected]
        independent=dict(workbooks=42,grain=len(grain),periods={k+":"+m:v for (k,m),v in periods.items()},
                         source_watermark=sha(source),file=sha((folder/"workbooks.zip").read_bytes()))
    elif t=="T06":
        fixture=SPEC/"F11/input_v1/pilot/fixture.py"
        with closing(runpy.run_path(str(fixture))["make_db"]()) as db:
            units=db.execute("SELECT sum(units) FROM work_fact WHERE work_mode='production'").fetchone()[0]
            # Count the native number of time rows per employee-day to reproduce direct-join multiplicity.
            times={(e,d):n for e,d,n in db.execute("SELECT employee_id,work_date,count(*) FROM time_fact WHERE work_mode='production' GROUP BY employee_id,work_date")}
            dup=sum(u*times[(e,d)] for e,d,u in db.execute("SELECT employee_id,work_date,units FROM work_fact WHERE work_mode='production'"))
        for row in rows:
            assert row["original_units"]==units and row["raw_join_units"]==dup and row["source_fixture"]==sha(fixture.read_bytes())
            assert row["source_history"]==[[1,"raw"],[2,"candidate"]] and row["operational_read"]=="inactive"
            claim=dict(task=t,scope="SIM production facts",lesson=row["lesson"],original_units=units,raw_join_units=dup,
                       source=sha(fixture.read_bytes()),drafts={n:r["response"] for n,r in row["drafts"].items()})
            assert sha(wire(claim))==row["claim"] and row["knowledge_id"]=="join-grain-"+row["cell"]
            original=dict(scope=["local-domain","SIM","research"],source_fixture=claim["source"],claim=row["claim"],original_units=units,raw_join_units=dup)
            assert sha(wire(original))==row["independent_evidence"]
        independent=dict(source=sha(fixture.read_bytes()),native_units=units,direct_join_units=dup,
                         unique_candidate_ids=len({r["knowledge_id"] for r in rows}),authority="candidate-only")
    else:
        oracle=ROOT/"tests/system/cases/CASE-04/oracle"
        prereg=json.loads((oracle/"preregistration.json").read_bytes())
        raw=(oracle/"source.json").read_bytes()
        assert sha(raw)==prereg["pins"]["source.json"]
        body=json.loads(raw)
        base=body["baseline"]
        gap=max(0,base["demand"]-base["capacity"])
        alternative={}
        for opt in body["options"]:
            cost=opt["units"]*opt["unit_cost"];capacity=opt["units"]*opt["unit_capacity"]
            alternative[opt["id"]]=dict(cost=cost,extra_capacity=capacity,remaining_unmet=max(0,gap-capacity),feasible=cost<=body["budget"])
        counter=body["counterevidence"]
        for row in rows:
            comparison=row["comparison"]
            assert row["authority_source"]==row["resource_sha256_after"]==sha(raw)
            assert comparison["initial_unmet"]==gap and comparison["options"]==alternative and comparison["budget"]==body["budget"]
            assert comparison["counterevidence_unmet"]==max(0,counter["demand"]-counter["capacity"])
            assert row["staffing_authorized"] is False and row["gate"]=="Blocked" and comparison["state"]=="pending_human_decision"
            assert comparison["causal_claim"]=="unsupported" and row["validation"]["differences"]==0 and len(row["receipt_ids"])>=2
        independent=dict(source_sha256=sha(raw),initial_unmet=gap,costed_alternatives=alternative,staffing="blocked")
    return dict(subject=directory,sha256=sha(manifest.read_bytes()),original_inventory=sha(inventory.read_bytes()),
                keys=len(keys),matched_draft_hashes=len(keys)*2,independent=independent)


if __name__=="__main__":
    out=Path(sys.argv[1]);out.mkdir(exist_ok=True,parents=True)
    for task in sys.argv[2:]:
        claim=check_shard(task,DIRS[task])
        claim["reviewer"]="Codex /root/caseflows, separate from producer"
        with (out/(task+".json")).open("x",encoding="utf8") as f:json.dump(claim,f,indent=2,ensure_ascii=False)
        print(task,claim["keys"])
