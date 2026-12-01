"""Reconcile every 018 benchmark key, original receiver and ordinary business predicate to its measured scope."""
from collections import Counter
from datetime import datetime
import gzip,json,sys
from pathlib import Path
import jsonschema
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_shard_completion import key,lines,pin,linked_rows,measure
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
from verify_system_observed import connection
from verify_system_reuse import digest

def references(tree):
    if isinstance(tree,dict):
        if "path" in tree and "sha256" in tree:yield tree
        else:
            for v in tree.values():yield from references(v)
    if isinstance(tree,list):
        for v in tree:yield from references(v)

def models(result):
    data=read(pin(result));models={}
    for file in data["rows"]:
        with connection(pin(file)) as db:
            for t,a,s,blob,h in db.execute("select task,variant,seed,raw,sha256 from cells"):
                assert digest(blob)==h
                row=json.loads(blob);native=row["delivery"];choice=native["response"]["content"].strip();m=(t,a,s)
                assert m not in models
                models[m]=(h,row["options"]["ABC".index(choice)],row["options"],row["receipt"]["sha256"],native["input_tokens"],native["response"]["tokens_predicted"])
    return models

def verify():
    ev=OUT.parent/"evaluation";d=ev/"business-shards-018";exec_ref=ref(d/"result.json");src=read(pin(exec_ref));current=src["candidate"]
    bundle=ref(d/"component-equivalence.json");bridge=read(pin(bundle));m0=read(OUT/"installed-reference.json")["candidate"]
    assert bridge["previous"]==m0 and bridge["current"]==current==read(OUT/"installed-reference-018.json")["candidate"]
    wire=[exec_ref,bundle,*src["inputs"].values()];windows=[]
    with ZipFile(pin(current)) as new,ZipFile(pin(m0)) as old:
        for domain,scope in bridge["paths"].items():
            for member,h in scope["members"].items():assert digest(new.read(member))==digest(old.read(member))==h
            for f in references(scope):
                pin(f);wire.append(f)
            for f in scope["current_checks"]:assert read(pin(f))["run_binding"]["candidate"]==current
    bounded=read(pin(src["inputs"]["bounded"]));schema=jsonschema.Draft202012Validator(read(pin(bounded["schema"])))
    views={r:models(ref(ev/("decision-matrix-fixed-"+r)/"result.json")) for r in ("018","016-r2")}
    prior=ref(OUT/"shard-completion-016-r2.json");prior_scope=read(pin(prior));wire+=[prior,ref(OUT/"matrix-pair-018.json"),ref(OUT/"business-T02-018.json")]
    m=read(OUT/"matrix-pair-018.json");reg=m["registration"];binding=m["run_binding"];windows.extend(binding["window_sources"])
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={};all_counts=Counter();ends=[];summaries={}
    destination=OUT/"business-keys-018";destination.mkdir(exist_ok=True)
    for task,info in src["cards"].items():
        node=info["card"];joined=lines(pin(info["cells"]));wire.append(info["cells"])
        expected={k for k in views["018"] if k[0]==task};assert len(joined)==len(expected)==42 and {key(r) for r in joined}==expected
        b={}
        for mode in ("fixed","free"):
            l=bounded["cards"][node][mode]["records"];wire.append(l);items=lines(pin(l));assert len(items)==42 and {key(r) for r in items}==expected
            for r in items:schema.validate(r);b[mode,key(r)]=r
        count=Counter();fresh=[];render=[]
        for entry in joined:
            k=key(entry);baserow=dict(b["fixed",k]);n=entry["native"];status="not_run";obj=None;full=None
            for mode in ("fixed","free"):
                basis=b[mode,k];x=entry[mode];assert x["source"]==basis["output_ref"].split(";")[0] and x["status"]==basis["status"] and x["score"]==basis["score"]["correct"] and basis["score"]["eligibility"]==1
            assert not any(v for v in baserow["prohibited_events"].values() if v is not None)
            if n:
                code,choice,answers,body_pin,used_in,used_out=views["018"][k];kind=n["method"];count[kind]+=1
                source=n["raw"];obj=source.get("file",source);wire.extend(references(source));physical=pin(obj)
                if kind=="separate_018_policy_model":
                    assert task=="T02" and n["model_sha256"] is None
                    with connection(physical) as db:
                        blob,h=db.execute("select raw,sha256 from cells where variant=? and seed=?",k[1:]).fetchone()
                    record=json.loads(blob);assert digest(blob)==source["sha256"]==h
                    ok=bool(record["final"]["citations"] and record["final"]["facts"])
                else:
                    assert n["model_sha256"]==code and "#cells.sha256="+code+";" in baserow["output_ref"]
                    observed=linked_rows(physical)[k] if "key" in source else read(physical)
                    actual=next(observed[v] for v in ("model_sha256","model_row","raw_sha256","model_observation","model_pin") if v in observed)
                    if kind=="equivalent_016_native_scope":
                        assert task in ("T05","T-AC-12","T-AC-13","T-AC-16")
                        a=n["additional"];wire.extend(references(a))
                        assert views["016-r2"][k][1:]==views["018"][k][1:] and actual==views["016-r2"][k][0]==a["previous_model"]["raw"] and a["previous_selected"]==a["current_selected"]==choice
                        assert a["components"]==bundle and a["domain"]==("replicas" if task=="T-AC-16" else "orders")
                        if a["domain"]=="orders":
                            assert a["input_comparison"]["original_request"]==observed["request"] and a["input_comparison"]["confirmed_route"]==observed["route"] and a["input_comparison"]["original_destination"]==observed["source"]
                        else:assert a["input_comparison"] and a["current_selected"]==observed["selected"]
                        assert prior_scope["nodes"][node]["status"]=="PASS"
                    else:assert kind=="direct_018" and actual==code
                    ok=bool(measure(observed,task,bool(baserow["score"]["correct"])))
                    btime=next(observed[f] for f in ("started","started_at","began","begin") if f in observed)
                    etime=next(observed[f] for f in ("finished","ended_at","ended","end") if f in observed)
                    if kind=="direct_018":
                        assert binding["started_at"]<=btime<=etime
                        ends.append((etime,obj["path"],obj["sha256"]))
                    observed_duration=(datetime.fromisoformat(etime)-datetime.fromisoformat(btime)).total_seconds()*1000
                assert ok==n["passed"],(k,ok,n["passed"])
                full=int(ok);status="completed" if ok else "failed"
            count[status]+=1
            if task=="T02":continue
            base=baserow;source_ref=base["output_ref"]
            base["score"]={**base["score"],"scope":"measured_business_operation","business_end_to_end":full,"bounded_output":source_ref,"business_source":n["raw"] if n else None,"business_version":(m0["sha256"] if n and n["method"]=="equivalent_016_native_scope" else current["sha256"]) if n else None}
            base["status"]=status;base["failure_reason"]=None if status=="completed" else ("Observed business predicate failed" if status=="failed" else "Specialist native output unavailable for this key")
            base["output_ref"]=obj["path"]+"#"+"/".join(map(str,k)) if obj else None
            if obj:
                base["latency_ms"]=observed_duration;base["observed_at"]=etime;base["trace_refs"]=[*base["trace_refs"],base["output_ref"]];base["evidence_refs"]=[*base["evidence_refs"],obj["sha256"]]
            schema.validate(base);render.append(base)
        summaries[node]=dict(count);all_counts.update(count)
        if task=="T02":continue
        file=destination/(node+".jsonl.gz");encoded=gzip.compress(b"".join((json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(",",":"))+"\n").encode() for v in render),mtime=0)
        if not file.exists():file.write_bytes(encoded)
        assert file.read_bytes()==encoded;item=ref(file);wire.append(item)
        measured=count["completed"]+count["failed"];assert measured==(0 if node=="W12-B17" else 42)
        finding=f"42 distinct prescribed keys in each budget regime. Actual native operations for {measured}/42: {count['direct_018']} measured on 018 and {count['equivalent_016_native_scope']} from previously executed equal inputs and identical named component dependencies. {count['completed']} met the joint predicate and {count['failed']} did not. All 42 are eligible. Unknown event counters are preserved. "+info["scope"]
        classify(nodes,graph,node,"PASS" if measured==42 else "PARTIAL",finding,item)
    assert [all_counts[k] for k in ("direct_018","separate_018_policy_model","equivalent_016_native_scope","completed","failed","not_run")]==[756,42,168,409,557,42]
    latest,path,h=max(ends);windows.append(dict(path=path,sha256=h));wire.extend(windows)
    wire=list({obj["path"]:obj for obj in wire}.values());assert all(pin(v) for v in wire)
    return save("shard-completion-018",dict(revision="CR-F2-005",candidate_sha256=m["candidate_sha256"],registration=reg,execution=exec_ref,recalculator=ref(Path(__file__).resolve()),nodes=nodes,counts=summaries,separate_t02=ref(OUT/"business-T02-018.json"),run_binding=dict(candidate=current,dataset=binding["dataset"],runner=binding["runner"],raw=wire,registered_at=binding["registered_at"],started_at=binding["started_at"],ended_at=latest,window_sources=windows,isolation=binding["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
