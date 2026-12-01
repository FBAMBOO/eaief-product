"""Observe real M05 supersession, removal and the transition from unknown to estimated to received."""
from pathlib import Path
import json
import sys
from tempfile import gettempdir, TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from context_fixture import authority
from eaief.context import ContextService
from eaief.ui.view_4 import project
from native_model import LocalModel


def run(out):
    inp=ROOT/".runtime/verified"
    tmp=Path(gettempdir())
    c=json.loads((inp/"E2/context/evidence/fixtures.json").read_bytes())[0]
    task=c["case"]
    pg=tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    meter=LocalModel(inp,tmp/"e3q11-llama",tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    c["snap"]["items"].append(dict(c["snap"]["items"][4],kind="background",text="Optional synthetic local note.",root="local/support"))
    with TemporaryDirectory(prefix="eaief-inspector-delta-",ignore_cleanup_errors=True) as td:
        with authority(inp,pg,Path(td),[c]) as a:
            svc=ContextService(a["catalog"],a["gate"],Path(td)/"contexts.sqlite",meter.tokenize,a["resolve_credential"])
            def current():
                ref=svc.prepare(task,c["question"],"full")
                return svc.reopen(ref)|dict(reference=ref)
            first=current()
            key=next(r["source_ref"]["id"] for r in first["documents"] if r["kind"]=="value")
            old=c["snap"]["items"][int(key.rsplit("-",1)[1])]
            a["item"](task,key,dict(old,tenant="site_east",text="Current synthetic limit has been revised to 20 kg.",root="authority/storage/v2"),revision=2)
            deleted=next(r["source_ref"]["id"] for r in first["documents"] if r["kind"]=="background")
            a["grant"](task,2,dict(entities=[v for v in a["grants"][task]["entities"] if v!=deleted]))
            second=current()
            chain=dict(task_id=task,v1=first,v2=second,receipts=[])
            def metric():return project(chain)["metrics"]["input_tokens"]
            diff=project(chain)["changes"]
            assert diff==dict(previous=1,current=2,added=0,removed=1,replaced=1)
            unobserved=metric();assert unobserved=={"observation":"unobservable"}
            second["estimated_input_tokens"]=True
            assert metric()==unobserved
            second["estimated_input_tokens"]=len(meter.tokenize(second["prompt"]))
            estimate=metric();assert estimate["observation"]=="estimate" and estimate["count"]>0
            receipt=svc.deliver(second["reference"])
            second["receipt"]=receipt|dict(observed=a["receiver"][-1])
            chain["receipts"].append(receipt["body_sha256"])
            actual=metric();assert actual["observation"]=="actual" and actual["count"]==estimate["count"]
            try:svc.reopen(first["reference"])
            except PermissionError:old_inaccessible=True
            else:raise AssertionError("Superseded source reopened")
            evidence=dict(native_deltas=diff,removed=deleted,replaced=key,unobservable=unobserved,estimate=estimate,actual=actual,
                          superseded_native_reference_denied=old_inaccessible,bool_estimate_rejected=True)
    out.mkdir(parents=True,exist_ok=False)
    (out/"observations.json").write_text(json.dumps(evidence,indent=2),"utf8")
    print(diff,actual["count"])


if __name__=="__main__":run(Path(sys.argv[1]))
