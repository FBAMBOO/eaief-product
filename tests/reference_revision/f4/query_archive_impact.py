"""Exercise the durable query proof in release 011 against the original keyed business oracle."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from gzip import compress, decompress
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import RUN, atomic, encoded, read, ref, require

OUT = RUN/"query-archive-impact-011"
TARGET = RUN/"reference-product-011/EAIEF-REF.zip"
PRIOR = RUN/"report-impact-010/registered-keys-010.jsonl.gz"
SOURCE = ROOT/"evidence/revised-generic/20261130/f4/revised-analysis-matrix/bindings.sqlite"
TASKS = {"T01","T-AC-01","T-AC-09"}


def run():
    rows = [json.loads(v) for v in decompress(PRIOR.read_bytes()).splitlines()]
    require(len(rows)==1008 and sum(r["task"] in TASKS for r in rows)==126,"Unexpected registered keys")
    OUT.mkdir(exist_ok=True)
    scope = OUT/"scope.json"
    plan = encoded({"build":ref(TARGET),"previous":ref(PRIOR),"original":ref(SOURCE),"driver":ref(Path(__file__).resolve()),
                    "tasks":sorted(TASKS),"queries":126,"criteria":"Reopen each process's receipt in an independent read-only connection after exit, compare native plan, five source documents, SQL, source watermark and keyed results; retain both original model responses."})
    if scope.exists():
        require(scope.read_bytes()==plan,"Recorded scope changed")
    else:
        atomic(scope,plan)
    storage=OUT/"executions.sqlite"
    binding_db=OUT/"bindings.sqlite"
    with closing(sqlite3.connect(SOURCE.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        experiments={(a,b,c):(json.loads(g),d) for a,b,c,g,d in db.execute("SELECT task,variant,seed,authority,drafts FROM bindings") if a in TASKS}
    require(len(experiments)==126,"Missing prior controls")
    with TemporaryDirectory(prefix="eaief011-") as tmp:
        home=Path(tmp).resolve()
        with ZipFile(TARGET) as package:
            for name,pin in json.loads(package.read("inventory.json")).items():
                file=(home/name).resolve()
                require(file.is_relative_to(home) and sha256(package.read(name)).hexdigest()==pin,"Invalid package")
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(package.read(name))
        shutil.copytree(ROOT/".runtime/verified",home/".runtime/verified",copy_function=os.link)
        cmd=[Path(gettempdir())/"e3q11a/service/python.exe","-I","-B","-X","utf8",
             home/"integrations/20261130/analysis-workspace/workspace.py"]
        def call(args):
            proc=subprocess.run([*cmd,*map(str,args)],capture_output=True,timeout=180)
            require(proc.returncode==0,proc.stdout[-200:].decode("utf8","replace")+proc.stderr[-650:].decode("utf8","replace"))
            return json.loads(proc.stdout)
        fixture=home/"fixture"
        call(["example",fixture])
        def one(key):
            truth,drafts=experiments[key]
            actual=call(["productivity","--database",fixture/"facts.sqlite","--metric-catalog",fixture/"metric.json",
                         "--months","2026-10","2026-11","--cutoff",20,"--evidence-store",storage])
            pin=actual["execution_evidence"]["sha256"]
            with closing(sqlite3.connect(storage.resolve().as_uri()+"?mode=ro",uri=True,timeout=30)) as archive:
                raw=archive.execute("SELECT body FROM executions WHERE sha256=?",(pin,)).fetchone()[0]
            proof=json.loads(raw)
            require(sha256(raw).hexdigest()==pin and proof["plan_digest"]==actual["plan_digest"] and
                    proof["query"]==actual["query"] and actual["query"]["rows"]==truth["keyed_rows"] and
                    actual["analysis"]==truth["analysis"] and proof["query"]["watermark"]==truth["source_sha256"] and
                    len(proof["documents"])==len(proof["context"]["information_refs"])==5 and len(proof["physical_sources"])==3 and
                    sha256(proof["sql"].encode()).hexdigest()==proof["query"]["sql_sha256"],"Unresolved query proof")
            return (*key,pin,json.dumps(actual,ensure_ascii=False),drafts)
        with closing(sqlite3.connect(binding_db)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS bindings(task,variant,seed,receipt UNIQUE,actual,drafts,PRIMARY KEY(task,variant,seed))")
            done=set(db.execute("SELECT task,variant,seed FROM bindings"))
            with ThreadPoolExecutor(max_workers=6) as pool:
                for result in pool.map(one,sorted(experiments.keys()-done)):
                    with db:
                        db.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?)",result)
            observations={(a,b,c):p for a,b,c,p in db.execute("SELECT task,variant,seed,receipt FROM bindings")}
    require(observations.keys()==experiments.keys() and len(set(observations.values()))==126,"Missing unique observations")
    index=OUT/"registered-keys-011.jsonl.gz"
    links=[dict(task=r["task"],variant=r["variant"],seed=r["seed"],prior=sha256(encoded(r)).hexdigest(),
                execution=observations.get((r["task"],r["variant"],r["seed"]))) for r in rows]
    atomic(index,compress(b"".join(json.dumps(r,sort_keys=True).encode()+b"\n" for r in links),mtime=0))
    atomic(OUT/"impact.json",encoded({"candidate":ref(TARGET),"scope":ref(scope),"prior":ref(PRIOR),"index":ref(index),
        "bindings":ref(binding_db),"execution_store":ref(storage),"fresh_query_and_readback":126,"retained_prior_keys":882,
        "reused_model_responses_on_affected_keys":252,"new_model_scores":0}))
    print("126 native executions and 126 post-exit proof readbacks verified")


if __name__=="__main__":
    run()
