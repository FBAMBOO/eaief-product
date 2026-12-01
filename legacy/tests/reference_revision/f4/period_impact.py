"""Replay registered analysis keys through the selected-period public entry in the 008 distribution."""
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory, gettempdir
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime,timezone
import sqlite3
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import RUN, atomic, encoded, ref, require

OUT = RUN/"period-impact-008"
PREV = RUN/"knowledge-impact-007/registered-keys-007.jsonl.gz"
PRODUCT = RUN/"reference-product-008/EAIEF-REF.zip"
HARNESS = Path("tests/benchmark/synthesis/bind_analysis_matrix.py")
ENTRY = Path("integrations/20261130/analysis-workspace/workspace.py")
TASKS = {"T01","T02","T-AC-01","T-AC-09"}

def collect(home):
    """Check the period API's public receipt and the independently reconciled original business values."""
    sys.path.insert(0,str((ROOT/HARNESS).parent))
    from bind_analysis_matrix import rules_fixture
    old_db=ROOT/"evidence/revised-generic/20261130/f4/revised-analysis-matrix/bindings.sqlite"
    dataset=home/"input"
    exe=Path(gettempdir())/"e3q11a/service/python.exe"
    def call(args):
        p=subprocess.run([exe,"-I","-B","-X","utf8",home/ENTRY,*map(str,args)],capture_output=True,timeout=160)
        require(p.returncode==0,p.stderr.decode("utf8","replace")[-600:] or p.stdout.decode("utf8","replace")[-600:])
        return p.stdout
    call(["example",dataset])
    policy=next((ROOT/".runtime/verified/F11/input_v1").glob("DEL-07_*.md"))
    corpus,_=rules_fixture(policy.read_text("utf8"))
    rules=dataset/"governed.json"
    rules.write_text(json.dumps(corpus),encoding="utf8")
    new=OUT/"observed"
    new.mkdir(exist_ok=True)
    with closing(sqlite3.connect(old_db.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        prior=db.execute("SELECT task,variant,seed,cli_stdout,authority,drafts FROM bindings").fetchall()
    def one(row):
        task,arm,seed,original,authority,drafts=row
        truth=json.loads(authority)
        if task=="T02":
            raw=call(["rules","--corpus",rules,"--department","ACME-SIM","--term","training case","--as-of","2026-11-24"])
            current=json.loads(raw)
            old=json.loads(original)
            require(current["status"]==old["status"]=="cited" and current["exceptions"]==old["exceptions"]==[]
                    and [x["statement"] for x in current["current"]]==[x["statement"] for x in old["current"]]
                    and {x["citation"]["key"]:x["statement"] for x in current["history"]}==
                        {x["citation"]["key"]:x["statement"] for x in old["history"]},"Rule basis changed")
        else:
            raw=call(["productivity","--database",dataset/"facts.sqlite","--metric-catalog",dataset/"metric.json",
                      "--cutoff",20,"--months","2026-10","2026-11"])
            actual=json.loads(raw)
            require(actual["state"]=="ok" and actual["query"]["rows"]==truth["keyed_rows"]
                    and actual["query"]["independent_keyed"]==truth["keyed_rows"] and actual["analysis"]==truth["analysis"]
                    and actual["query"]["parameters"]=={"m1":"2026-10","m2":"2026-11","cutoff":20}
                    and actual["query"]["watermark"]==truth["source_sha256"] and actual["metric_roots"]
                    and actual["plan_digest"] and actual["reference"],"Independent period result mismatch")
        return task,arm,seed,raw,authority,drafts
    receipt=new/"bindings.sqlite"
    with closing(sqlite3.connect(receipt)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS bindings(task,variant,seed,cli_stdout BLOB,authority BLOB,drafts BLOB,PRIMARY KEY(task,variant,seed))")
        done=set(db.execute("SELECT task,variant,seed FROM bindings"))
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs=[pool.submit(one,row) for row in prior if tuple(row[:3]) not in done]
            try:
                for future in as_completed(jobs):
                    with db:
                        db.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?)",future.result())
            except BaseException:
                for job in jobs: job.cancel()
                raise
        counts=dict(db.execute("SELECT task,count(*) FROM bindings GROUP BY task"))
    require(counts=={task:42 for task in TASKS},"Incomplete keyed replay")
    report={"counts":counts,"cli_invocations":sum(counts.values()),"linked_model_drafts":2*sum(counts.values()),
            "database":ref(receipt)["sha256"],"gold":ref(old_db),"checked_at":datetime.now(timezone.utc).isoformat(),
            "judgement":"Selected-period public API provides independent_keyed, metric_roots and plan_digest; the legacy entry's probe/executed counters do not exist on this entry."}
    atomic(new/"manifest.json",encoded(report))


def run():
    rows = [json.loads(s) for s in gzip.decompress(PREV.read_bytes()).splitlines()]
    keys = [r for r in rows if r["task"] in TASKS]
    require(len(rows)==1008 and len(keys)==168,"Unexpected benchmark registration")
    OUT.mkdir(exist_ok=True)
    scope = {"candidate":ref(PRODUCT),"prior_index":ref(PREV),"driver":ref(ROOT/HARNESS),
             "tasks":sorted(TASKS),"keys":168,"period":["2026-10","2026-11"],"cutoff":20,
             "operations":"126 selected-period queries and 42 ordinary rule lookups; retain both original advisory outputs per key."}
    registration = OUT/"scope.json"
    if registration.exists():
        require(registration.read_bytes()==encoded(scope),"Changed registered scope")
    else:
        atomic(registration,encoded(scope))
    with TemporaryDirectory(prefix="e8period-") as tmp:
        home = Path(tmp).resolve()
        with ZipFile(PRODUCT) as z:
            for n,h in json.loads(z.read("inventory.json")).items():
                p=(home/n).resolve()
                b=z.read(n)
                require(p.is_relative_to(home) and sha256(b).hexdigest()==h,"Invalid product member")
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b)
        shutil.copytree(ROOT/".runtime/verified",home/".runtime/verified",copy_function=os.link)
        # The frozen comparative runner and model observations are external inputs to the product.
        env = home/HARNESS
        env.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/HARNESS,env)
        collect(home)
    report=json.loads((OUT/"observed/manifest.json").read_bytes())
    require(report["counts"]=={t:42 for t in TASKS} and report["cli_invocations"]==168
            and report["linked_model_drafts"]==336,"Incomplete physical runs")
    database=ref(OUT/"observed/bindings.sqlite")
    require(report["database"]==database["sha256"],"Changed source observations")
    mappings=[{"task":r["task"],"variant":r["variant"],"seed":r["seed"],
               "prior_key_sha256":sha256(encoded(r)).hexdigest(),
               "native_database":database["sha256"] if r["task"] in TASKS else None} for r in rows]
    target=OUT/"registered-keys-008.jsonl.gz"
    atomic(target,gzip.compress(b"".join(json.dumps(r,sort_keys=True).encode()+b"\n" for r in mappings),mtime=0))
    atomic(OUT/"impact.json",encoded({"candidate":ref(PRODUCT),"scope":ref(registration),"index":ref(target),
         "raw":database,"execution":ref(OUT/"observed/manifest.json"),"registered_keys":1008,"rerun_keys":168,
         "retained_original_mappings":840,"new_model_inferences":0,"formal_business_scores":0,
         "controller":"The deployment controller is exercised by separately scoped deployment and recovery trials."}))
    print(report["counts"])


if __name__=="__main__":
    run()
