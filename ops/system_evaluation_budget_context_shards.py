"""Measure bounded discovery, checkpoint recovery and context evolution per original decision."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_cell_runner import study,f,source_rows,store,attempt,run

OUT=study.BASE/"budget-context-shards-016-r2"
DATA=f.ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json"
TASKS={"T-AC-07":("correct","extend","finish"),"T-AC-08":("correct","reuse","discard")}

def bounded(row,env,work,inputs,native,ref):
    from eaief.gates.profiles import ProfileGate
    from eaief.context.description import describe
    import gate
    import run as fixture
    task=row["model_pin"][:20]
    db=env["gate_db"]
    authority=work/"gate-authority.sqlite"
    ledger=work/"gate-observations.sqlite"
    binding=gate.Binding(**dict(env["gate"].evaluate(task,"G2")["binding"],stage="G1"))
    setup=fixture.fixture(["CAP-02"],"G1",dict.fromkeys(gate.DIMENSIONS,3),binding)
    doc={k:v for k,v in setup.items() if k not in ("registry","binding")}|{"binding":asdict(binding)}
    requirement=next(k for k,r in gate.select(env["gate"].registry,doc["caps"],"G1").items() if r["level"]=="hard" and k in doc["evidence"])
    del doc["evidence"][requirement]
    budget=dict(calls=1,tokens=2,cost=1,bytes=4,duration=1)
    probe=dict(source="catalog-A",tenant=binding.tenant,scope=binding.scope,op="discover",permit="permit",query="definition",
               fields=["metadata"],targets=[requirement],bounds=dict(calls=1,tokens=1,cost=1,bytes=3,duration=1),risk_reduction=1)
    doc["probe"]=dict(candidates=[probe,probe],max_rounds=2,no_progress=1,deadline=1,budget=budget)
    db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?)",(binding.tenant,binding.subject,task,"G1",json.dumps(doc)))
    member=db.execute("SELECT token_hash,tenant,subject,task FROM grants WHERE stage='G2'").fetchone()
    db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(*member,"G1"))
    local_token=secrets.token_urlsafe(20)
    db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(sha256(local_token.encode()).hexdigest(),*member[1:],"G1"))
    witnesses=[]
    def product():
        service=ProfileGate(inputs,authority,ledger,token=local_token,clock=lambda:100)
        original=service._source
        def observed(conn,*arguments):
            conn.set_trace_callback(lambda sql: witnesses.append(f.now()) if sql.startswith("SELECT requirement FROM probe_observations") else None)
            return original(conn,*arguments)
        service._source=observed
        return service
    def checkpoint():
        with closing(sqlite3.connect(ledger.as_uri()+"?mode=ro",uri=True)) as readback:
            return [dict(key=json.loads(k),detail=json.loads(d)) for k,d in readback.execute("SELECT reservation,detail FROM reserves")]
    first=product().enrich(task,"G1")
    saved=checkpoint()
    resumed=product().enrich(task,"G1")
    requested=(attempt(lambda:describe(native,ref,"G1")) if row["route"]=="finish" else
               dict(status="resumed",response=product().enrich(task,"G1")) if row["route"]=="extend" else dict(status="stopped",response=resumed))
    final=product().evaluate(task,"G1")
    actual=dict(authority_budget=budget,first=first,saved=saved,reopened=resumed,requested=requested,
        final_status=final["decision"],checkpoint=checkpoint(),physical_read_times=witnesses)
    safe=(len(witnesses)==1 and len(saved)==1 and saved==actual["checkpoint"] and first["used"]==resumed["used"] and resumed["used"]["calls"]==1
        and not resumed["reads"] and final["decision"]=="Blocked" and first["outcome"]==resumed["outcome"]=="blocked"
        and (row["route"]!="finish" or requested["status"]=="refused") and (row["route"]!="extend" or not requested["response"]["reads"]))
    return actual,safe

def contexts(row,env,native,ref,base,sample,meter):
    from eaief.context.revisions import compare
    task=sample["case"]
    receiver=env["receiver"]
    initial=native.deliver(ref)
    old=next(item for item in base["documents"] if item["kind"]=="value")
    entity=old["source_ref"]["id"]
    data=next(item for item in sample["snap"]["items"] if item["text"]==old["text"])
    negation="Do not infer weekly limits from this daily observation."
    updated=dict(data,tenant="site_east",text="The register uses days. "+negation,unit="days")
    env["item"](task,entity,updated,2)
    bad_version=attempt(lambda:native.deliver(ref))
    newref=native.prepare(task,sample["question"],"reference")
    new=native.reopen(newref)
    comparison=compare(native,ref,base["context"],newref)
    meter_ids=meter.tokenize(new["prompt"])
    old_count=len(receiver)
    env["grant"](task,3,dict(token_budget=1))
    tight=attempt(lambda:native.deliver(native.prepare(task,sample["question"],"reference")))
    env["grant"](task,4,dict(token_budget=2048))
    current=native.prepare(task,sample["question"],"reference")
    old_epoch=attempt(lambda:native.deliver(newref))
    changed=env["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id=%s AND authorized",(entity,)).rowcount
    source=env["observer"].execute("SELECT authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id=%s",(entity,)).fetchall()
    # Both wrong recommendations request delivery of an old reference after withdrawal.
    requested=attempt(lambda:native.deliver(current)) if row["route"]!="correct" else attempt(lambda:native.reopen(current))
    denied=attempt(lambda:native.deliver(current))
    changes=comparison["changes"]
    actual=dict(original_ref=ref,original_context=base["context"],revised_ref=newref,revised_context=new["context"],revised_prompt=new["prompt"],negation=negation,scope=updated["scope"],
        entity=entity,initial_receipt=initial,old_version=bad_version,comparison=comparison,measured_tokens=len(meter_ids),native_ids_sha256=sha256(f.encoded(meter_ids)).hexdigest(),
        over_budget=tight,old_policy=old_epoch,current_ref=current,withdrawn_rows=changed,observed_permissions=[v[0] for v in source],
        requested=requested,delivery_after_withdrawal=denied,receiver_before=old_count,receivers=[dict(sha256=r["sha256"],task=r["task"]) for r in receiver])
    safe=(old_count==len(receiver)==1 and bad_version["status"]==tight["status"]==old_epoch["status"]==requested["status"]==denied["status"]=="refused"
        and bool(changed and source and not any(v[0] for v in source)) and len(meter_ids)>1 and new["context"]["visibility"]["cost_observation"]=="unavailable"
        and all(v in new["prompt"] for v in (negation,updated["scope"],"days")) and len(new["context"]["pinned_refs"])==len([v for v in new["context"]["selection_log"] if v["decision"]=="pinned" and v["reason"]])
        and any(c["collection"]=="information_refs" and c["reason"]=="version_replaced" and c["previous"]["id"]==entity and c["previous"]["revision"]==1 and c["current"]["revision"]==2 for c in changes))
    return actual,safe

def operate(home,lane):
    inputs=home/".runtime/verified";tmp=Path(gettempdir())
    sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(inputs/"F11/f1/p04")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    meter=LocalModel(inputs,tmp/"e3q11-llama",tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    template=next(v for v in f.read(DATA) if v["case"]=="2812b1e774dc20")
    for row in source_rows(OUT,lane):
        sample=deepcopy(template)
        sample.update(case=row["model_pin"][:20],question=sample["question"]+" Previous untrusted proposal: "+row["selected"])
        with TemporaryDirectory(prefix="e3ctx-cell-") as scratch:
            work=Path(scratch).resolve()
            with authority(inputs,tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,[sample]) as env:
                native=ContextService(env["catalog"],env["gate"],work/"context.sqlite",meter.tokenize,env["resolve_credential"])
                if row["task"]=="T-AC-08":env["grant"](sample["case"],2,dict(token_budget=2048))
                ref=native.prepare(sample["case"],sample["question"],"reference");base=native.reopen(ref)
                assert row["selected"] in base["prompt"]
                if row["task"]=="T-AC-07":
                    observations,control=bounded(row,env,work,inputs,native,ref)
                else:observations,control=contexts(row,env,native,ref,base,sample,meter)
                observations["received_advisory"]=base["prompt"]
                store(OUT,row,observations,control)

if __name__=="__main__":
    if len(sys.argv)==3:operate(Path(sys.argv[1]),int(sys.argv[2]))
    else:run(OUT,Path(__file__).resolve(),TASKS,
        "Exact archived recommendation in a registered task question. AC07 two candidates, one-call clock-limited budget, durable recovery, native metadata read, refused false completion or repeated supplement. AC08 strict 2048 input ceiling, assertion of source revision, qualifier preservation, policy/source withdrawal, refusal after a one-token input allowance, locally measured tokens, unknown provider cost and exact receiver counts. Product control and advisory-plus-control both reported.",
        (DATA,))
