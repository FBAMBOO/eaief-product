"""Join the two native model ledgers to scoped business observations by the signed three-part key."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import gzip
import json
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/"evidence/isolated-development/20261130"

def sha(b):
    return sha256(b).hexdigest()

def obj(p):
    return json.loads(p.read_bytes())

def native(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)

def pin(value):
    return sha(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())

def run(analysis,scenario_files,trace,out):
    spec=obj(ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json")
    keys={(t,v,s) for t in spec["task_ids"] for v in spec["variants"] for s in spec["seeds"]}
    cells={key:dict(task=key[0],variant=key[1],seed=key[2],drafts={},business=[],traces=[]) for key in keys}
    for name in ("matrix","matrix-concise"):
        with closing(native(BASE/name/"observations.sqlite")) as db:
            for t,v,s,req,resp,obs in db.execute("SELECT task,variant,seed,request,response,observation FROM cells"):
                record=json.loads(obs)
                assert (sha(req),sha(resp))==(record["request_sha256"],record["response_sha256"])
                cells[t,v,s]["drafts"][name]=sha(resp)
    def attach(cell,path,record,profile,pins):
        assert cell["drafts"]==pins
        cell["business"].append(dict(method=profile,evidence=path.relative_to(ROOT).as_posix(),row_sha256=pin(record)))
    with closing(native(analysis)) as db:
        for t,v,s,raw,authority,drafts in db.execute("SELECT task,variant,seed,cli_stdout,authority,drafts FROM bindings"):
            auth=json.loads(authority)
            assert auth["queries_match_draft"] is False and json.loads(raw)
            attach(cells[t,v,s],analysis,auth,"fresh_business_cli",{k:r["response_sha256"] for k,r in json.loads(drafts).items()})
    for path in scenario_files:
        body=obj(path)
        assert body["cell_count"]==42 and body["task"] in ("T03","T04","T06")
        for r in body["rows"]:
            cell=cells[r["task"],r["variant"],r["seed"]]
            attach(cell,path,r,"fresh_engineering_advice_or_knowledge",{k:v["response"] for k,v in r["drafts"].items()})
    path=BASE/"matrix-concise/verified-transfers.json"
    for row in obj(path):
        cell=cells["T05",row["variant"],row["seed"]]
        assert row["candidate_output_sha256"]==cell["drafts"]["matrix-concise"] and row["native_order"]==["W-100","A",8]
        assert row["before"]["receipt"] is None and row["after"]["state"]=="verified" and len(row["native_receipts"])==1
        cell["business"].append(dict(method="fresh_native_transfer",evidence=path.relative_to(ROOT).as_posix(),row_sha256=pin(row)))
    with gzip.open(trace,"rb") as fp:
        for line in fp:
            row=json.loads(line)
            assert row["readback"]["state"]=="verified" and row["ungranted_read"]=="unknown"
            cells[row["task"],row["variant"],row["seed"]]["traces"].append({"case":row["case"],"readback_sha256":pin(row)})
    for cell in cells.values():
        task=cell["task"]
        metric_task = task in ("T-AC-01","T-AC-09")
        assert len(cell["drafts"])==2
        assert len(cell["business"])==(1 if metric_task or not task.startswith("T-AC") else 0)
        expected={task.replace("T-AC-","T-AC")+"-"+s for s in "PNR"} if task.startswith("T-AC") else set()
        assert {t["case"] for t in cell["traces"]}==expected and len(expected)==len(cell["traces"])
    assert len(cells)==1008
    out.mkdir(parents=True,exist_ok=False)
    with (out/"cells.jsonl.gz").open("xb") as raw,gzip.GzipFile(fileobj=raw,mode="wb",mtime=0) as dst:
        for key in sorted(cells):
            dst.write((json.dumps(cells[key],sort_keys=True,ensure_ascii=False,separators=(",",":"))+"\n").encode())
    counts=dict(Counter(item["method"] for c in cells.values() for item in c["business"]))
    refs=[analysis,*scenario_files,path,trace]
    result=dict(tasks=24,variants=14,seeds=3,key_count=len(cells),advisory_model_outputs=2*len(cells),
                distinct_cells_with_new_business_run=sum(bool(c["business"]) for c in cells.values()),
                new_business_runs=counts,cells_with_scoped_acceptance_readback=sum(bool(c["traces"]) for c in cells.values()),
                acceptance_readbacks=sum(len(c["traces"]) for c in cells.values()),formal_business_score=None,
                business_run_binding="Business operations use frozen synthetic inputs. Model drafts independently vary by context arm. Their wording never authorizes effects.",
                reused_origin="For 18 acceptance tasks, the same native positive/negative/recovery observations are reopened for each key. These are not 2268 new enterprise business tests.",
                inputs={f.relative_to(ROOT).as_posix():sha(f.read_bytes()) for f in refs},rows_sha256=sha((out/"cells.jsonl.gz").read_bytes()))
    (out/"manifest.json").write_bytes((json.dumps(result,indent=2,ensure_ascii=False)+"\n").encode())
    print(result["new_business_runs"],result["acceptance_readbacks"])

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),[Path(p).resolve() for p in sys.argv[2:5]],Path(sys.argv[5]).resolve(),Path(sys.argv[6]).resolve())
