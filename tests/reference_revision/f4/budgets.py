"""Compare a common one-document budget against exhaustion of the same authorized retrieval plan."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import sqlite3
import sys
from tempfile import gettempdir
from time import perf_counter

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"tests/benchmark/synthesis"),str(ROOT/"tests/context")]
from sim_sources import packet
from native_model import LocalModel

def raw(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
def pin(b):return sha256(b).hexdigest()

def run(out,n_jobs):
    out.mkdir(parents=True,exist_ok=True)
    basis=ROOT/".runtime/verified"
    origin=ROOT/"evidence/isolated-development/20261130/matrix-concise"
    source=origin/"sources.sqlite"; registration=json.loads((origin/"registration.json").read_bytes())
    spec=json.loads((basis/"F11/tests/benchmark_manifest.example.json").read_bytes())
    dataset=basis/"F11/input_v1/benchmark/dataset.json"
    tasks={t["id"]:t for t in json.loads(dataset.read_bytes())["tasks"]}
    temp=Path(gettempdir())
    model=LocalModel(basis,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    protocol=dict(candidate=pin((ROOT/"evidence/reference-revision/20261130/reference-product-004/EAIEF-REF.zip").read_bytes()),
                  task_manifest=pin(dataset.read_bytes()),model=model.weights_sha256,role="analyst",environment="SIM",
                  corpus=pin(source.read_bytes()),arm_planner=pin((ROOT/"tests/benchmark/synthesis/sim_sources.py").read_bytes()),
                  runner=pin(Path(__file__).read_bytes()),arms=spec["variants"],seeds=spec["seeds"],randomization_seed=91337,
                  fixed="At most one authorized native document read after per-arm candidate selection.",
                  free="No per-arm limit on authorized reads. Stop on exhaustion of the fixed corpus plan.",
                  natural_terminal="Empty eligible set or native plan exhausted. Shared one-token model availability probe, localhost, no writing.",
                  complementary_claim="This measures unconstrained retrieval cost, not unconstrained end-to-end business completion.",
                  fee_schedule=None,formal_business_budget=None)
    assert protocol["corpus"]==registration["source_snapshot"] and protocol["task_manifest"]==spec["dataset_sha256"]
    lock=out/"registration.json"
    if not lock.exists():lock.write_bytes(raw(protocol))
    assert raw(protocol)==lock.read_bytes()
    dbase=out/"observations.sqlite";keys=list(product(tasks,spec["variants"],spec["seeds"],("fixed","free")))
    Random(91337).shuffle(keys)
    with closing(sqlite3.connect(dbase)) as db,db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS runs(task,arm,seed,protocol,state,request BLOB,response BLOB,observation BLOB,PRIMARY KEY(task,arm,seed,protocol))")
        done=set(db.execute("SELECT task,arm,seed,protocol FROM runs"))
    todo=[k for k in keys if k not in done]
    def worker(work):
        if not work:return
        with model.server() as infer,closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as db,closing(sqlite3.connect(dbase,timeout=90)) as book:
            for tid,arm,seed,regime in work:
                t=tasks[tid];domains=t["case_id"] if isinstance(t["case_id"],list) else [t["case_id"]]
                _,pins,operations=packet(db,tid,t["prompt"],domains,arm)
                eligible=[]
                for domain in sorted(domains):
                    for name,k,digest in db.execute("SELECT name,kind,pin FROM sources WHERE domain=? AND environment='SIM' AND role='analyst' AND live=1 ORDER BY kind,name",(domain,)):
                        if digest in pins and k in ("data","definition","memory"):eligible.append((domain,name,digest))
                reads=[]
                for domain,name,digest in eligible[:1] if regime=="fixed" else eligible:
                    blob,=db.execute("SELECT body FROM sources WHERE domain=? AND name=? AND pin=? AND environment='SIM' AND role='analyst' AND live=1",(domain,name,digest)).fetchone()
                    reads.append(dict(domain=domain,name=name,source=digest,content=pin(blob.encode()),bytes=len(blob.encode())))
                words=", ".join(r["name"] for r in reads) or "none"
                prompt="Is the supplied list of authorized business documents nonempty? Respond Y or N only. Documents: "+words+"\nAnswer:"
                req=dict(prompt=prompt,temperature=0,seed=seed,n_predict=2,cache_prompt=False,grammar='root ::= "Y" | "N"',stop=["\n"])
                started=perf_counter()
                try:
                    response=infer(raw(req))
                    state="observed" if response.get("content","").strip() in ("Y","N") else "inconclusive"
                except (OSError,TimeoutError,ValueError) as err:
                    state="error";response=dict(error=type(err).__name__,detail=str(err))
                obs=dict(reads=reads,available=len(eligible),stop="common_limit" if len(eligible)>len(reads) else "exhausted",
                         arm_operations=operations,native_model_ms=(perf_counter()-started)*1000,usage=response.get("timings"),
                         expected_availability="Y" if reads else "N",request_sha256=pin(raw(req)),response_sha256=pin(raw(response)),tariff=None)
                with book:book.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",(tid,arm,seed,regime,state,raw(req),raw(response),raw(obs)))
    with ThreadPoolExecutor(n_jobs) as pool:list(pool.map(worker,[todo[i::n_jobs] for i in range(n_jobs)]))
    with closing(sqlite3.connect(dbase)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert len(keys)==2016 and set(keys)==set(db.execute("SELECT task,arm,seed,protocol FROM runs"))
        rows=db.execute("SELECT protocol,state,response,observation FROM runs").fetchall()
    metrics={}
    for regime in ("fixed","free"):
        selected=[(state,json.loads(resp),json.loads(ob)) for tag,state,resp,ob in rows if tag==regime]
        metrics[regime]=dict(cells=len(selected),observed=sum(s=="observed" for s,_,_ in selected),native_reads=sum(len(o["reads"]) for _,_,o in selected),
            bytes=sum(sum(v["bytes"] for v in o["reads"]) for _,_,o in selected),exhausted=sum(o["stop"]=="exhausted" for _,_,o in selected),
            available_label_correct=sum(r.get("content","").strip()==o["expected_availability"] for _,r,o in selected))
    (out/"summary.json").write_bytes(raw(dict(metrics=metrics,ledger_sha256=pin(dbase.read_bytes()),protocol=pin(lock.read_bytes()),business_score=None)))

if __name__=="__main__":run(Path(sys.argv[1]).resolve(),int(sys.argv[2]))
