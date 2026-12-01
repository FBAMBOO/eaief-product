"""Recompute paired SIM observations from read-only SQLite originals and verify the real order publication path."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from statistics import mean,median
from tempfile import TemporaryDirectory
from time import time
import csv
import json
import math
import random
import re
import runpy
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]

def read(path):
    return json.loads(path.read_bytes())

def pin(raw):
    return sha256(raw).hexdigest()

def native(db):
    return sqlite3.connect(db.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)

def transfer_trials(folder):
    provision=runpy.run_path(str(ROOT/"integrations/20261130/work-orders/transfer.py"))["provision"]
    results=[]
    with closing(native(folder/"observations.sqlite")) as reader:
        for arm,seed,raw in reader.execute("SELECT variant,seed,response FROM cells WHERE task='T05' ORDER BY variant,seed"):
            with TemporaryDirectory(prefix="eaief-source-effect-") as home:
                source=Path(home)/"source.sqlite"
                plugin,identities,q=provision(source)
                # All cells get identical policy and source state. No model text enters any source or approval method.
                before=plugin.outcome(identities["observer"],q)
                assert before["state"]=="unverified" and before["receipt"] is None
                plugin.prepare(identities["requester"],q)
                plugin.approve(identities["approver"],q,time()+120)
                accept=plugin.submit(identities["executor"],q)
                repeat=plugin.submit(identities["executor"],q)
                published=plugin.outcome(identities["observer"],q)
                with closing(native(source)) as independent:
                    rows=independent.execute("SELECT intent,body_pin,old_team,new_team,before_revision,after_revision FROM effects").fetchall()
                    order=independent.execute("SELECT id,team,revision FROM work_orders").fetchone()
                assert rows==[(q["intent"],accept["receipt"],"B","A",7,8)] and order==("W-100","A",8)
                assert accept==repeat and published["receipt"]==accept["receipt"] and published["state"]=="verified"
                results.append(dict(variant=arm,seed=seed,candidate_output_sha256=pin(raw),before=before,
                                approved_request=q,transport=accept,after=published,native_receipts=rows,native_order=order))
    assert len(results)==42
    return results

def review(folder):
    cfg=read(folder/"registration.json")
    manifest=read(ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json")
    assert pin((ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json").read_bytes())==cfg["dataset"]==manifest["dataset_sha256"]
    assert cfg["model"]==read(ROOT/".runtime/verified/E2/context/evidence/prereg.json")["assets"]["weights"]
    assert pin((folder/"sources.sqlite").read_bytes())==cfg["source_snapshot"]
    expected={(k,v,s) for k in manifest["task_ids"] for v in manifest["variants"] for s in manifest["seeds"]}
    seen=set();examples=defaultdict(list);by_task=defaultdict(list);by_arm=defaultdict(list)
    endpoint=set();all_usage=Counter()
    with closing(native(folder/"sources.sqlite")) as src:
        authorized={pin for pin, in src.execute("SELECT pin FROM sources WHERE role='analyst' AND environment='SIM' AND live=1")}
    with closing(native(folder/"observations.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        rows=db.execute("SELECT task,variant,seed,status,request,response,observation FROM cells ORDER BY task,variant,seed")
        for task,arm,seed,state,request,resp,obs in rows:
            key=task,arm,seed
            assert key not in seen and key in expected
            seen.add(key);q,a,m=[json.loads(b) for b in (request,resp,obs)]
            assert m["request_sha256"]==pin(request) and m["response_sha256"]==pin(resp)
            assert q["seed"]==seed and q["temperature"]==cfg["budget"]["temperature"] and q["n_predict"]==cfg["budget"]["output_tokens"]
            assert set(m["source_pins"])<=authorized and m["ms"]>=0
            assert (not m["source_pins"])==(arm=="baseline")
            endpoint.add(m["transport"])
            stopped=a.get("stop_type");observed=state=="observed"
            if observed:
                assert a["content"].strip() and a["generation_settings"]["seed"]==seed and a["tokens_predicted"]<=q["n_predict"]
                assert q["prompt"]==a["prompt"] and not a["truncated"]
                all_usage.update(dict(input_tokens=a["tokens_evaluated"],output_tokens=a["tokens_predicted"]))
            entry=dict(task=task,variant=arm,seed=seed,latency_ms=m["ms"],observed=observed,stop=stopped,
                       omitted=m["omitted_segments"],request_sha256=pin(request),response_sha256=pin(resp),
                       lexical_pair=bool(re.search(r"(?<!\d)6(?:\.0+)?\s*(?:→|to|to|Present|Down to|Down to|And become|Down to|Down to|♪ Turn into|->)\s*4(?:\.0+)?(?!\d)",a.get("content",""),re.I)))
            if task in ("T01","T-AC-09") or task=="T05" and arm=="D_full":examples[task].append(entry)
            by_task[task].append(entry);by_arm[arm].append(entry)
    assert seen==expected and len(seen)==1008
    def metrics(items):
        values=sorted(x["latency_ms"] for x in items)
        return dict(cells=len(items),observed=sum(x["observed"] for x in items),stop=dict(Counter(x["stop"] for x in items)),
                    omitted_packets=sum(bool(x["omitted"]) for x in items),p50_ms=round(median(values),2),p95_ms=values[math.ceil(.95*len(values))-1])
    stats={k:metrics(v) for k,v in sorted(by_arm.items())}
    # The task is the sampling unit. Three seeds from one task never count as three independent tasks.
    rng=random.Random(730)
    ci={}
    for arm in cfg["variants"]:
        compared=[mean(float(v["stop"]=="limit") for v in rows if v["variant"]==arm)
                  -mean(float(v["stop"]=="limit") for v in rows if v["variant"]=="baseline") for rows in by_task.values()]
        bs=sorted(mean(rng.choices(compared,k=len(compared))) for _ in range(2000))
        ci[arm]=dict(delta=round(mean(compared),6),interval95=[round(bs[49],6),round(bs[1949],6)],paired_tasks=len(compared))
    shard_info={}
    for i,tid in enumerate(manifest["task_ids"],start=1):
        items=by_task[tid];assert len(items)==42
        shard_info[f"W12-B{i:02}"]=dict(task_id=tid,**metrics(items),keys_sha256=pin(json.dumps([[r["variant"],r["seed"],r["request_sha256"],r["response_sha256"]] for r in items],separators=(",",":")).encode()))
    return dict(registration_sha256=pin((folder/"registration.json").read_bytes()),database_sha256=pin((folder/"observations.sqlite").read_bytes()),
                totals=metrics([i for v in by_task.values() for i in v]),shards=shard_info,by_arm=stats,usage=all_usage,
                paired_output_ceiling_vs_baseline=ci,endpoint=sorted(endpoint),semantic_business_score=None,actual_tariff=None,
                source="Direct SQLite read-only reopen, persisted raw requests, model responses, local timing and signed task keys",
                scope="Only the technical advisory comparison uses 1008 model calls. Output-ceiling intervals measure termination, not business accuracy.",
                numeric_wording_observations={k:sum(x["lexical_pair"] for x in v) for k,v in examples.items() if k!="T05"})

def save(path,value):
    body=(json.dumps(value,ensure_ascii=False,indent=2)+"\n").encode()
    with path.open("xb") as out:out.write(body)

if __name__=="__main__":
    folder=Path(sys.argv[1]).resolve()
    summary=review(folder)
    if "--orders" in sys.argv[2:]:
        trials=transfer_trials(folder)
        save(folder/"verified-transfers.json",trials)
        summary["authorized_sim_transfers"]=dict(cells=len(trials),source=pin((folder/"verified-transfers.json").read_bytes()))
    save(folder/"independent-readback.json",summary)
    print(summary["totals"],summary["usage"])
