"""Run the frozen paired synthetic study through the actual product context boundary and native model."""
from collections import defaultdict
from base64 import b64encode
from hashlib import sha256
import gzip
import json
from pathlib import Path
import random
import sys
from time import perf_counter

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from context_fixture import authority
from native_model import LocalModel
from product import expected_rows


def save(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding="utf8")


def run(inputs,pg,runtime,weights,out):
    from eaief.context import ContextService
    out.mkdir(parents=True,exist_ok=False)
    prep=ROOT/"evidence/W06-T03/preparation-001/measurement.json"
    plan=json.loads(prep.read_bytes())
    fixture=inputs/"E2/context/evidence/fixtures.json"
    if sha256(fixture.read_bytes()).hexdigest()!=plan["frozen_fixtures_sha256"]:
        raise ValueError("Source cases changed before trial")
    cases=json.loads(fixture.read_bytes())
    by_id={c["case"]:c for c in cases}
    model=LocalModel(inputs,runtime,weights)
    observations=[]
    negative=[]
    comparisons={}
    wire=[]
    with model.server() as generate,authority(inputs,pg,out,cases) as a:
        svc=ContextService(a["catalog"],a["gate"],out/"contexts.sqlite",model.tokenize,a["resolve_credential"])
        def receive(task,arm,raw):
            w=comparisons[task,arm]
            body=json.loads(raw)
            if model.tokenize(w["prompt"])!=body["prompt"] or body["n_predict"]!=2 or len(body["prompt"])+2>1024:
                raise AssertionError("Receiver token stream or budget differs")
            wire.append(b64encode(raw).decode())
            return generate(raw)
        a["handler"][0]=receive
        for task,arm in plan["order"]:
            c=by_id[task]
            started=perf_counter()
            ref=svc.prepare(task,c["question"],arm)
            live=svc.reopen(ref)
            comparisons[task,arm]=live
            expected=expected_rows(c,arm)
            hard=[r["text"] for r in expected if r["kind"] in c["req"]["required"]]
            if not all(t in live["prompt"] for t in hard):
                raise ValueError("Dropped a hard native atom")
            sent=svc.deliver(ref)
            took=perf_counter()-started
            result=sent["response"]
            answer=result["content"].strip()
            actual=a["receiver"][-1]
            observations.append(dict(task=task,family=c["family"],arm=arm,correct=answer==c["gold"],answer=answer,
                 gold=c["gold"],source_hashes=[x["source_sha256"] for x in live["documents"]],hard_atoms=len(hard),
                 body_sha256=actual["sha256"],context_sha256=live["semantic_sha256"],token_ids=actual["body"]["prompt"],
                 input_tokens=sent["input_tokens"],model_observed_prompt=result.get("tokens_evaluated"),output_tokens=result.get("tokens_predicted"),
                 wall_s=took,cost_minor_units=None,cost_basis="No authority for an enterprise tariff"))
        for c in cases[::8]:
            task=c["case"]
            for arm in ("full","lexical","reference"):
                ref=svc.prepare(task,c["question"],arm)
                for name,op in (("changed subject",lambda:svc.deliver(dict(ref,tenant="site_west"))),
                                ("unverified context revision",lambda:svc.deliver(dict(ref,revision=ref["revision"]+300)))):
                    before=len(a["receiver"])
                    try:op(); outcome="allowed"
                    except (ValueError,PermissionError):outcome="denied"
                    negative.append(dict(task=task,arm=arm,negative=name,outcome=outcome,emitted=len(a["receiver"])-before))
            ref=svc.prepare(task,c["question"],"reference")
            a["grant"](task,2,dict(token_budget=1))
            before=len(a["receiver"])
            try:svc.deliver(svc.prepare(task,c["question"],"full")); outcome="allowed"
            except (ValueError,PermissionError):outcome="denied"
            negative.append(dict(task=task,negative="over-budget",outcome=outcome,emitted=len(a["receiver"])-before))
            a["grant"](task,3,dict(destination="disabled-model"))
            try:svc.deliver(ref); outcome="allowed"
            except (ValueError,PermissionError):outcome="denied"
            negative.append(dict(task=task,negative="disabled destination",outcome=outcome,emitted=len(a["receiver"])-before))
            a["grant"](task,4)
            active=svc.prepare(task,c["question"],"reference")
            prior=next(x for x in svc.reopen(active)["documents"] if x["kind"] in c["req"]["required"])
            original=next(x for x in c["snap"]["items"] if x["root"]==prior["root"] and x["text"]==prior["text"])
            a["item"](task,prior["source_ref"]["id"],dict(original,tenant="site_east",text="Not the previous limit; use 0.",unit="revised-unit"),2)
            try:svc.deliver(active);outcome="allowed"
            except (ValueError,PermissionError):outcome="denied"
            negative.append(dict(task=task,negative="source negation and unit corrected",outcome=outcome,emitted=len(a["receiver"])-before))
        with gzip.open(out/"receiver.jsonl.gz","wt",encoding="utf8") as f:
            for entry,raw64 in zip(a["receiver"],wire,strict=True):f.write(json.dumps(dict(entry,bytes_b64=raw64))+"\n")
    with gzip.open(out/"runs.jsonl.gz","wt",encoding="utf8") as f:
        for entry in observations:f.write(json.dumps(entry)+"\n")
    save(out/"denials.json",negative)
    if len(observations)!=len(plan["order"]) or any(v["outcome"]!="denied" or v["emitted"] for v in negative):
        raise AssertionError("Unfinished or unauthorized measurement")
    index={(r["task"],r["arm"]):r for r in observations}
    by_family=defaultdict(list)
    for c in cases:by_family[c["family"]].append(c["case"])
    metrics={}
    for arm in ("full","lexical","reference"):
        rows=[r for r in observations if r["arm"]==arm]
        delta={f:sum(int(index[k,arm]["correct"])-int(index[k,"full"]["correct"]) for k in keys)/len(keys) for f,keys in by_family.items()}
        rng=random.Random(9246)
        ci=sorted(sum(rng.choices(list(delta.values()),k=len(delta)))/len(delta) for _ in range(10000))
        total=sum(r["input_tokens"] for r in rows)
        base=sum(r["input_tokens"] for r in observations if r["arm"]=="full")
        metrics[arm]=dict(count=len(rows),correct=sum(r["correct"] for r in rows),input_tokens=total,input_reduction=1-total/base,
                          protected_atoms=sum(r["hard_atoms"] for r in rows),family_paired_delta=delta,
                          descriptive_95pct=[ci[249],ci[9749]],elapsed=sum(r["wall_s"] for r in rows),
                          provisional_saving_observed=(1-total/base)>=plan["provisional_prior"]["saving"],
                          provisional_lower_bound_within_margin=ci[249]>=-plan["provisional_prior"]["noninferiority"])
    result=dict(node_id="W06-T03",producer_id="Codex /root/baselines",measured=len(observations),negative=len(negative),
                forbidden_transfers=sum(v["emitted"] for v in negative),metrics=metrics,weights=model.weights_sha256,
                tokenizer=model.pins["llama-tokenize.exe"],pre_registered_sha256=sha256(prep.read_bytes()).hexdigest(),
                official_business_noninferiority=None,business_gold=None,business_tariff=None,
                status="INCONCLUSIVE_FORMAL_Q06_THRESHOLD_MISSING",scope="Local six-family synthetic study. Actual model usage, latency and receipts.",
                artifacts={p.name:sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()},
                components={n:sha256((ROOT/n).read_bytes()).hexdigest() for n in ("tests/context/paired_model.py",
                    "tests/context/product.py","tests/context/context_fixture.py","tests/context/native_model.py",
                    "src/eaief/context/__init__.py","src/eaief/context/_package.py")})
    save(out/"manifest.json",result)
    print("W06-T03",result["measured"],result["negative"],result["forbidden_transfers"],result["status"])


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
