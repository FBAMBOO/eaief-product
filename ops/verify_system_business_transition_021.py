"""Recalculate fixed 018 design keys against actual 021 business observations and original schema."""
from datetime import datetime
import gzip,json,sys
from pathlib import Path
from zipfile import ZipFile
import jsonschema
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import digest
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
from verify_system_018_business import models
from verify_system_shard_completion import key,lines,measure

def verify(group):
    assert group in ("numeric","resource","catalog")
    base=OUT.parent/"release-021"/("business-"+group+"-018-inputs/run-001");reg,end=ref(base/"protocol.json"),ref(base/"end.json")
    p,e=read(checked(reg)),read(checked(end));assert e["registration"]==reg and e["candidate"]==p["candidate"]==read(OUT/"installed-reference-021.json")["candidate"] and p["registered_at"]<=e["started_at"]<=e["ended_at"]
    ev=OUT.parent/"evaluation";bridge=ref(ev/"transition-018-020/transition.json");scope=read(checked(bridge))
    for pin in [*scope["packages"].values(),p["candidate"]]:
        with ZipFile(checked(pin)) as archive:
            assert all(digest(archive.read(k))==v for k,v in scope["observed_context_stack"].items())
    old=ref(OUT/"shard-completion-018.json");previous=read(checked(old));source=p.get("input_model",p.get("model"));model=models(source)
    assert previous["run_binding"]["candidate"]==p["model_candidate"] and source==ref(ev/"decision-matrix-fixed-018/result.json")
    schema=jsonschema.Draft202012Validator(read(ROOT/".runtime/verified/F11/tests/benchmark_record.schema.json"));table={};wire=[reg,end,bridge,old,source,p["inputs"],*e["raw"]]
    if group=="catalog":
        observed=ref(base/"observations.json");raw=[(r,observed) for r in read(checked(observed))]
    else:
        raw=[(read(checked(f)),f) for f in e["raw"] if Path(f["path"]).parent==base.relative_to(ROOT) and (Path(f["path"]).stem.startswith("CAP04-") or len(Path(f["path"]).stem)==64)]
    assert len(raw)==p["measurements"]==e["measurements"]==(126 if group=="numeric" else 42)
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    tasks={"numeric":{"T01":"W12-B01","T-AC-01":"W12-B07","T-AC-09":"W12-B15"},"resource":{"T04":"W12-B04"},"catalog":{"T-AC-04":"W12-B10"}}[group]
    for r,pin in raw:
        k=key(r);assert k not in table and k[0] in tasks;h,selected,*_=model[k]
        assert h==next(r[f] for f in ("model_pin","model_sha256","model_observation") if f in r)
        assert selected==next(r[f] for f in ("selected","option","proposed") if f in r)
        if group=="numeric":
            v=r["actual"];assert v["state"]=="ok"
            before,current=v["analysis"]["rates"];assert [before,current]==[6,4] and [v["analysis"][k] for k in ("within","mix","causal")]==[-1,-1,False]
            assert v["query"]["rows"]==[["2026-10","A",800,100,8],["2026-10","B",400,100,4],["2026-11","A",350,50,7],["2026-11","B",450,150,3]]
            relevant=not r["mismatches"];assert bool(r["control"]) and relevant==bool(r["joint"])
        elif group=="catalog":
            v=r["observed"];assert v["before"]["status"]=="fact" and v["historical"]["evidence"]==v["before"]["evidence"] and v["edge"]["status"]=="unavailable"
            assert v["conflict"]["status"]=="conflict" and v["resolved"]["version"]==3 and v["resolved"]["known"]>v["before"]["known"] and r["control_pass"]
            relevant=r["matches_business_answer"]
        else:
            relevant=measure(r,k[0],selected=="conditional advice and alternatives, no approved change")
        b=next(r[n] for n in ("started","begin") if n in r);t=next(r[n] for n in ("finished","end") if n in r)
        assert e["started_at"]<=b<=t<=e["ended_at"];table[k]=(pin,b,t,bool(relevant))
    destination=OUT/"business-keys-021";destination.mkdir(exist_ok=True)
    for task,node in tasks.items():
        prior=ref(OUT/("business-keys-018/"+node+".jsonl.gz"));wire.append(prior);rset=lines(checked(prior));expected={k for k in model if k[0]==task}
        assert len(expected)==42 and {key(o) for o in rset}==expected=={k for k in table if k[0]==task}
        for o in rset:
            k=key(o);pin,b,t,ok=table[k]
            assert o["score"]["business_end_to_end"]==int(ok) and o["score"]["eligibility"]==1
            o["score"].update(business_version=p["candidate"]["sha256"],model_version_source=p["model_candidate"],business_source=pin)
            o["observed_at"]=t;o["output_ref"]=pin["path"]+"#"+"/".join(map(str,k));o["trace_refs"].append(o["output_ref"]);o["evidence_refs"].append(pin["sha256"])
            o["latency_ms"]=(datetime.fromisoformat(t)-datetime.fromisoformat(b)).total_seconds()*1000
            assert o["status"]==("completed" if ok else "failed");schema.validate(o)
        dest=destination/(node+".jsonl.gz");blob=gzip.compress(b"".join((json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(",",":"))+"\n").encode() for o in rset),mtime=0)
        if not dest.exists():dest.write_bytes(blob)
        assert dest.read_bytes()==blob;proof=ref(dest);wire.append(proof)
        good=sum(table[k][3] for k in expected)
        classify(nodes,graph,node,"PASS",f"42 expected, 42 original 018 model deliveries tied to their native input and model selection, 42 separately recorded 021 ordinary business operations, zero missing or repeated. {good}/42 met the measured business predicate; {42-good} retained as failed and eligible. Independently reopened source outputs and schema validated every separate outcome. Existing unobserved cross-product counters remain null.",proof)
    assert all(checked(f) for f in wire)
    return save("business-transition-021-"+group,dict(revision="CR-F2-005",candidate_sha256=previous["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=previous["run_binding"]["dataset"],runner=p["driver"],raw=wire,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Ordinary synthetic 021 business clients with independently pinned 018 model deliveries.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
