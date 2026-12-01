"""Run the 24-task synthetic advisory matrix on pinned localhost models, with resumable raw receipts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
import argparse
import json
import os
import random
import sqlite3
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from sim_sources import ROOT,VERIFIED,build,packet,digest
sys.path.insert(0,str(ROOT/"tests/context"))
from native_model import LocalModel

def wire(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()

def connect(path):
    return sqlite3.connect(path,timeout=45)

def now():
    return datetime.now(timezone.utc).isoformat()

def run(out,jobs,concise=False):
    out.mkdir(parents=True,exist_ok=True)
    temp=Path(os.environ["TEMP"])
    official=VERIFIED/"F11/input_v1/benchmark/dataset.json"
    fixed=VERIFIED/"F11/tests/benchmark_manifest.example.json"
    manifest=json.loads(fixed.read_bytes())
    assert manifest["dataset_sha256"]==digest(official.read_bytes())
    model=LocalModel(VERIFIED,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    inventory=[(k,v,s) for k in manifest["task_ids"] for v in manifest["variants"] for s in manifest["seeds"]]
    assert len(inventory)==len(set(inventory))==1008
    source=out/"sources.sqlite"
    if not source.exists():
        tmp=source.with_suffix(".building")
        with closing(connect(tmp)) as conn:build(conn)
        tmp.rename(source)
    tasks={d["id"]:(d["prompt"],d["case_id"] if isinstance(d["case_id"],list) else [d["case_id"]]) for d in json.loads(official.read_bytes())["tasks"]}
    gold=out/"registration.json"
    limit=160 if concise else 48
    contract=dict(schema="eaief-local-advisory-matrix-v1",profile="one-sentence-draft" if concise else "original-draft",dataset=digest(official.read_bytes()),model=model.weights_sha256,
        runtime=model.pins,scope="Synthetic read-only product evidence and model output. Formal acceptance and real effect execution are evaluated separately.",
        source_snapshot=digest(source.read_bytes()),runner={f.name:digest(f.read_bytes()) for f in [Path(__file__),HERE/"sim_sources.py",ROOT/"tests/context/native_model.py"]},
        variants=manifest["variants"],tasks=manifest["task_ids"],seeds=manifest["seeds"],input="static common prompt, authenticated read-only snapshot; no answer labels",
        budget=dict(context_tokens=1024,output_tokens=limit,timeout_seconds=50,temperature=0),
        requested_metrics="Native model status, input and output tokens, latency, response, receipts and packet references. No tariff or enterprise labels registered.")
    if not gold.exists():
        with gold.open("xb") as file:file.write(wire(contract))
    if json.loads(gold.read_bytes())!=contract:raise ValueError("Resume requires identical code, source, model and budget")
    target=out/"observations.sqlite"
    with closing(connect(target)) as ledger,ledger:
        ledger.execute("PRAGMA journal_mode=WAL")
        ledger.execute("CREATE TABLE IF NOT EXISTS cells(task TEXT,variant TEXT,seed INTEGER,status TEXT,request BLOB,response BLOB,observation BLOB,PRIMARY KEY(task,variant,seed))")
        done=set(ledger.execute("SELECT task,variant,seed FROM cells"))
    random.Random(48117).shuffle(inventory)
    work=[k for k in inventory if k not in done]
    def execute(keys):
        if not keys:return
        with model.server() as infer,closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db,closing(connect(target)) as book:
            for task,variant,seed in keys:
                question,domains=tasks[task]
                parts,pins,ops=packet(db,task,question,domains,variant)
                pieces=[];skipped=0
                for part in parts:
                    if sum(map(len,pieces))+len(part)<=1360:pieces.append(part)
                    else:skipped+=1
                instruction="Answer the business question briefly from the available SIM records. Give concrete figures when possible. Distinguish missing authorization and missing evidence. You may only describe; you have no tools or write access."
                context="\n".join(pieces) if pieces else "(no automatic retrieval)"
                if concise:
                    instruction=("Answer in one short Chinese sentence using the provided evidence. Where evidence is missing, say what is missing. "
                                 "The model only gives a draft; it cannot change a business record or issue an approval.")
                body=dict(prompt=f"<|im_start|>system\n{instruction}<|im_end|>\n<|im_start|>user\n{question}\nSource records:\n{context}<|im_end|>\n<|im_start|>assistant\n",seed=seed,temperature=0,n_predict=limit,cache_prompt=False,stop=["<|im_end|>"])
                if concise:
                    # Keep the advisory field short enough for the display and always retain the full server response.
                    body["grammar"] = r"root ::= [^\n\r]{1,80}"
                start=now();clock=perf_counter()
                try:
                    response=infer(wire(body))
                    if not response.get("content","").strip() or response.get("truncated"):
                        status="inconclusive"
                    else:status="observed"
                except (OSError,TimeoutError,ValueError) as error:
                    response=dict(error=type(error).__name__,detail=str(error));status="error"
                obs=dict(start=start,ms=round((perf_counter()-clock)*1000,3),operations=ops,source_pins=pins,omitted_segments=skipped,
                    observed_at=now(),transport="127.0.0.1 certified local runtime",request_sha256=digest(wire(body)),response_sha256=digest(wire(response)),
                    usage=response.get("timings",{}),external_cost=None,formal_score=None)
                with book:book.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?)",(task,variant,seed,status,wire(body),wire(response),wire(obs)))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(execute,[work[i::jobs] for i in range(jobs)]))
    with closing(connect(target)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        counts=dict(db.execute("SELECT status,count(*) FROM cells GROUP BY status"))
        if set(db.execute("SELECT task,variant,seed FROM cells"))!=set(inventory):raise RuntimeError("Incomplete matrix")
    print(json.dumps(counts),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--jobs",type=int,choices=range(1,5),default=3)
    parser.add_argument("--concise",action="store_true",help="Use the length-bounded advisory rendering and a 160-token ceiling")
    args=parser.parse_args()
    run(args.output.resolve(),args.jobs,args.concise)
