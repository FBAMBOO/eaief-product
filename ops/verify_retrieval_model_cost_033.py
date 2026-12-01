"""Reconcile the registered model assets and actual local inference costs for both 033 runs."""
from contextlib import closing
from datetime import datetime
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,read,ref,checked
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-033"


def observations(seal,model_hash):
    metrics={};all_keys=set()
    for mode,run in seal["regimes"].items():
        groups={}
        for p in run["rows"]:
            with closing(sqlite3.connect(checked(p).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,arm,seed,blob,raw_hash in db.execute("select task,variant,seed,raw,sha256 from cells"):
                    key=mode,task,arm,seed;assert key not in all_keys and sha256(blob).hexdigest()==raw_hash
                    all_keys.add(key);row=json.loads(blob);sent=row["receipt"] is not None
                    m=groups.setdefault(arm,dict(keys=0,sent=0,refused=0,prompt_tokens=0,generated_tokens=0,prompt_ms=0.,generation_ms=0.,
                                                  largest_input_plus_reserved=0,peak_generated_tokens=0,model_paths=set()))
                    m["keys"]+=1;m["sent"]+=sent;m["refused"]+=not sent
                    if not sent:continue
                    call=row["receipt"];out=row["delivery"];resp=out["response"];timing=resp["timings"]
                    assert call["sha256"]==out["body_sha256"] and resp["tokens_evaluated"]==len(call["body"]["prompt"])
                    actual=resp["tokens_evaluated"];generated=resp["tokens_predicted"];reserved=call["body"]["n_predict"]
                    assert generated==timing["predicted_n"] and 0<generated<=reserved==2 and actual+reserved<=1024
                    assert timing["prompt_ms"]>=0 and timing["predicted_ms"]>=0 and actual==row["submitted_tokens"]
                    m["prompt_tokens"]+=actual;m["generated_tokens"]+=generated
                    m["prompt_ms"]+=timing["prompt_ms"];m["generation_ms"]+=timing["predicted_ms"]
                    m["largest_input_plus_reserved"]=max(m["largest_input_plus_reserved"],actual+reserved)
                    m["peak_generated_tokens"]=max(m["peak_generated_tokens"],generated);m["model_paths"].add(resp["model"])
        assert set(groups)=={"baseline","D_full"} and all(g["keys"]==72 for g in groups.values())
        for g in groups.values():g["model_paths"]=sorted(g["model_paths"])
        metrics[mode]=groups
    assert len(all_keys)==288
    weights={str(Path(name).resolve()) for groups in metrics.values() for g in groups.values() for name in g["model_paths"]}
    assert len(weights)==1
    with Path(weights.pop()).open("rb") as f:assert file_digest(f,"sha256").hexdigest()==model_hash
    return metrics,all_keys


def verify():
    measured=BASE/"model-1p5/measured-run.json";record=read(measured)
    plan=read(checked(record["registration"]));end=read(checked(record["native"]))
    supply=read(checked(plan["weight_supply"]));admission=read(checked(plan["asset_admission"]))
    assert plan["registered_license"]==supply["license"]=="Apache-2.0"
    assert admission["sha256"]==supply["expected_sha256"]==plan["research_model_sha256"]
    assert Path(supply["cached"]).stat().st_size==plan["research_model_bytes"]==read(checked(plan["descriptor"]))["bytes"]
    assert checked(plan["runtime"]) and plan["external_usd_limit"]==0
    assert end["registration"]==record["registration"] and end["candidate"]==plan["candidate"]
    larger,keys=observations(end,plan["research_model_sha256"])
    orig=read(checked(plan["previous_gate"]));old_plan=read(checked(orig["registration"]))
    smaller,old_keys=observations(orig,old_plan["sources"]["fixed"]["frozen_fields"]["model_sha256"])
    assert keys==old_keys and orig["candidate"]==end["candidate"]
    resources=[];seconds=0.;rss=0
    for ptr in record["resources"]:
        r=read(checked(ptr));assert r["model"]==plan["research_model_sha256"] and r["bytes"]==plan["research_model_bytes"]
        assert r["before"]["ProcessId"]==r["after"]["ProcessId"]
        cpu=sum(r["after"][k]-r["before"][k] for k in ("KernelModeTime","UserModeTime"))/1e7
        assert r["cpu_seconds"]==cpu>=0 and r["peak_working_set_bytes"]==r["after"]["PeakWorkingSetSize"]*1024
        assert r["native_threads"]==r["prompt_threads"]==2 and r["max_concurrent_model_servers"]==3
        assert plan["registered_at"]<=r["started"]<=r["finished"]<=end["finished"]
        resources.append((r["mode"],r["worker"]));seconds+=cpu;rss=max(rss,r["peak_working_set_bytes"])
    assert set(resources)=={(m,i) for m in ("fixed","free") for i in range(3)}
    duration=(datetime.fromisoformat(end["finished"])-datetime.fromisoformat(plan["registered_at"])).total_seconds()
    return immutable(BASE/"model-1p5/review/cost.json",dict(verifier=ref(Path(__file__)),measurements=ref(measured),registration=record["registration"],
        supply=plan["weight_supply"],asset_admission=plan["asset_admission"],original_run=plan["previous_gate"],
        comparisons={"0.5B":smaller,"1.5B":larger},large_native_server_cpu_seconds=seconds,large_peak_per_server_working_set_bytes=rss,
        large_elapsed_registration_to_seal_seconds=duration,generation_token_ceiling=2,total_token_ceiling=1024,
        external_usd_budget=0,model_provider="local loopback llama.cpp",research_model_bytes=plan["research_model_bytes"],
        scope="Per-call prompt and generation timings describe observed host load. Peak RSS is per server; CPU seconds cover the measured server interval. No provider-billed inference endpoint is used."))


if __name__=="__main__":print(verify())
