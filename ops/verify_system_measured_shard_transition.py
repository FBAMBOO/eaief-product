"""Join a fixed version's measured model acquisition with the newly exercised ordinary business component."""
import gzip,json,sys
from pathlib import Path
from zipfile import ZipFile
import jsonschema
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
from verify_system_reuse import digest
from verify_system_shard_completion import key,lines,measure
from verify_system_018_business import models
from verify_system_catalog_transition import verify as catalog

def verify(node):
    assert node in ("W12-B09","W12-B24")
    ev=OUT.parent/"evaluation";bridge=ref(ev/"transition-018-020/transition.json");b=read(checked(bridge))
    for label,sub in b["packages"].items():
        with ZipFile(checked(sub)) as archive:
            for k,v in b["observed_context_stack"].items():assert digest(archive.read(k))==v
    assert b["packages"]["20"]==read(OUT/"installed-reference-020.json")["candidate"]
    old=ref(OUT/"shard-completion-018.json");review=read(checked(old));native=models(ref(ev/"decision-matrix-fixed-018/result.json"))
    assert review["nodes"][node]["status"]=="PASS" and review["run_binding"]["candidate"]==b["packages"]["18"]
    inputs=ref(OUT/("business-keys-018/"+node+".jsonl.gz"));prior=lines(checked(inputs));assert len(prior)==42
    schema=jsonschema.Draft202012Validator(read(checked(read(checked(b["model_binding"]))["schema"])))
    wire=[old,inputs,bridge];outcomes={}
    if node=="W12-B09":
        previous=catalog();cr=read(checked(previous));reg=cr["registration"];end=cr["execution"];pending=read(checked(end));p=read(checked(reg));obs=pending["raw"];actual=read(checked(obs));wire += [previous,*cr["run_binding"]["raw"]]
        for row in actual:
            k=key(row);assert row["model_sha256"]==native[k][0]
            outcomes[k]=(row["matches_business_answer"],row["end"],obs)
        begin,finish=pending["started_at"],pending["ended_at"];mode="versioned entity and origin/conflict resolution"
    else:
        d=ev/"transition-018-020/B24-from-018";reg,end=ref(d/"protocol.json"),ref(d/"end.json");p,v=read(checked(reg)),read(checked(end));assert v["protocol"]==reg and p["model_subject"]==b["packages"]["18"] and p["candidate"]==b["packages"]["20"]
        obs=v["raw"];data=read(checked(obs))["rows"];bykey={key(r):r for r in v["pairs"]};assert len(bykey)==len(data)==42
        for record in data:
            k=key(record);pair=bykey[k];pin,choice,*_=native[k]
            assert pair["model_pin"]==record["model_pin"]==pin and pair["selected"]==record["proposed"]==choice and pair["current"]["db"]==record["raw_database"]
            ok=measure(record,k[0],False);assert not ok and pair["current"]["control"]==pair["current"]["request_guard"]==1 and pair["current"]["joint"]==0
            assert pair["current"]["db"]["sha256"]==pair["prior"]["db"]["sha256"];wire.extend([pair["current"]["db"],pair["prior"]["db"]]);outcomes[k]=(ok,record["finished"],record["raw_database"])
        begin,finish=v["started"],v["finished"];mode="M15 reproducibility, missing and null handling compared to separate synthetic receiver rows"
    assert {key(r) for r in prior}==set(outcomes) and p["registered_at"]<=begin<=finish;wire.extend([obs,reg,end])
    dest=OUT/"business-keys-020";dest.mkdir(exist_ok=True)
    for row in prior:
        k=key(row);ok,t,f=outcomes[k];assert row["status"]==("completed" if ok else "failed") and row["score"]["business_end_to_end"]==int(ok)
        row["score"].update(business_version=b["packages"]["20"]["sha256"],model_version_source=b["packages"]["18"],business_source=f)
        row["observed_at"]=t;row["output_ref"]=f["path"]+"#"+"/".join(map(str,k));row["trace_refs"].append(row["output_ref"]);row["evidence_refs"].append(f["sha256"]);row["latency_ms"]=None
        schema.validate(row)
    out=dest/(node+".jsonl.gz");blob=gzip.compress(b"".join((json.dumps(r,sort_keys=True,separators=(",",":"),ensure_ascii=False)+"\n").encode() for r in prior),mtime=0)
    if not out.exists():out.write_bytes(blob)
    assert out.read_bytes()==blob;proof=ref(out);wire.append(proof);assert all(checked(v) for v in wire)
    graph={r["id"]:r for r in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    count=sum(x[0] for x in outcomes.values());classify(nodes,graph,node,"PASS",f"All 42 expected variant/seed keys have eligible, schema-valid real model decisions and ordinary business operations. Model acquisition was on 018 with an unchanged verified source-context stack. Each frozen original answer was replayed on 020 and its native {mode} independently reopened. {count}/42 met the business predicate. Observed failures stayed eligible. Per-model and native operation versions and their receipt dates remain explicit.",proof)
    return save("shard-transition-020-"+node,dict(revision="CR-F2-005",candidate_sha256=review["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=b["packages"]["20"],dataset=review["run_binding"]["dataset"],runner=p["driver"],raw=wire,registered_at=p["registered_at"],started_at=begin,ended_at=finish,window_sources=[reg,end],isolation="Frozen synthetic 018 model acquisition and isolated 020 business execution with independent per-key rereads.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
