"""Recover every transmitted record and independently score the sealed development and causal trials."""
from collections import Counter,defaultdict
from hashlib import file_digest,sha256
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_block_order_development_035 import recover
from verify_system_literal_gate_030 import MODEL,literal_ids,vocabulary,decode
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/source-locator"
DEV=("ordinary","locator","baseline")


def wire(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def view(prompt,loc):
    left,after=prompt.rsplit("\nSource attributes: ",1)
    values,options=after.split("\nOptions:\n",1)
    if not loc:
        return left,json.loads(values),options
    raw,locator=values.split("\nSource locator",1)
    attributes=json.loads(raw)
    if locator.startswith(" (root = prefix + scope): "):
        obj=json.loads(locator.removeprefix(" (root = prefix + scope): "))
        assert set(obj)=={"prefix","scope"} and obj["scope"]
        root=obj["prefix"]+obj["scope"]
    else:
        assert locator.startswith(": ")
        obj=json.loads(locator[2:]);assert set(obj)=={"scope","root"}
        root=obj["root"]
    assert "scope" not in attributes and "root" not in attributes
    return left,dict(attributes,scope=obj["scope"],root=root),options


def verify():
    sealed=ref(AREA/"end.json");end=read(checked(sealed));reg=read(checked(end["registration"]))
    checked(reg["program"]);checked(reg["proposal"]);retry=ref(AREA/"worker-interpreter.json")
    assert read(checked(retry))["registration"]==end["registration"]
    for p in read(checked(retry))["import_diagnostics"].values():checked(p)
    path_correction=ref(AREA/"worker-path-correction.json");fix=read(checked(path_correction))
    assert fix["registration"]==end["registration"] and fix["previous_recovery"]==retry and fix["original_calls"]==0
    assert checked(fix["corrected_worker"]).read_bytes()==checked(reg["program"]).read_bytes().replace(b'trial.ROOT[p["path"]]',b'(trial.ROOT/p["path"])')
    checked(fix["driver"])
    for p in fix["failures"]:checked(p)
    with MODEL.open("rb") as inp:assert file_digest(inp,"sha256").hexdigest()==reg["weight"]
    with ZipFile(checked(reg["candidate"])) as archive:
        for name,pin in reg["members"].items():assert sha256(archive.read(name)).hexdigest()==pin
    vocab=vocabulary(MODEL);token_cache={};native={}
    def inspect(pin):
        r=read(checked(pin));body=r["body"];a=r["response"];p=r["prompt"]
        if p not in token_cache:token_cache[p]=literal_ids(p)
        ids=token_cache[p]
        assert decode(ids,vocab)==p.encode() and a["prompt"]==p and a["tokens_evaluated"]==len(ids)
        assert body["prompt"]==ids and r["wire_sha256"]==sha256(wire(body)).hexdigest()
        assert body["n_predict"]==2 and body["temperature"]==0 and body["grammar"]=="root ::= [ABC]" and body["cache_prompt"] is False and body["stop"]==["\n"]
        assert len(ids)+2<=1024 and 0<a["tokens_predicted"]<=2 and Path(a["model"]).samefile(MODEL)
        assert reg["registered_at"]<=r["started"]<=r["finished"]<=end["sealed_at"]
        answer=a["content"].strip();assert answer in ("A","B","C")
        assert (r["id"],r["arm"]) not in native
        native[r["id"],r["arm"]]=(r,answer,not a["truncated"],pin)
    for section in ("development-native","diagnostic-native"):
        for pin in end["raw"][section]:inspect(pin)
    assert len(native)==544
    public={q["group"]+"-"+q["id"]:q for q in read(checked(reg["public"]))}
    truth={}
    for group,path in reg["development_sources"].items():
        for q in read(checked(path)):
            domain,state,rotation,letter,doc=recover(group,q)
            ident=group+"-"+q["id"];item=public[ident]
            assert (doc,q["options"],q["question"])==(item["doc"],item["options"],item["question"])
            truth[ident]=(group,domain,state,rotation,letter)
    for ident,q in public.items():
        if q["group"]=="locator":
            d=q["doc"];attr=q["ask"]
            assert q["shape"]==("shared" if d["root"].endswith(d["scope"]) else "independent")
            value=d[attr];truth[ident]=("locator",q["domain"],q["shape"]+"/"+attr,q["rotation"],"ABC"[q["options"].index(value)])
    assert len(truth)==len(public)==138
    scores=defaultdict(Counter);subgroups=defaultdict(Counter);points={};missing=Counter();details=[]
    for ident,(group,domain,state,rotation,correct) in truth.items():
        doc=public[ident]["doc"]
        old=native[ident,"ordinary"][0];new=native[ident,"locator"][0]
        original=view(old["prompt"],False);restored=view(new["prompt"],True)
        assert original==restored and original[1]=={k:v for k,v in doc.items() if k!="text"}
        quoted=json.dumps(public[ident]["question"],ensure_ascii=False)
        assert ('Question:\n'+quoted+'\nAuthorized records:\n') in original[0]
        original_body=original[0].split("Authorized records:\nSource text:\n")[1]
        assert original_body=="\n".join("| "+l for l in doc["text"].split("\n"))
        no=native[ident,"baseline"][0]
        assert "No retrieved records." in no["prompt"] and "Source locator" not in no["prompt"]
        for arm in DEV:
            row,actual,complete,pin=native[ident,arm];ok=int(complete and actual==correct)
            assert row["body"]["seed"]==42
            points[group,domain,state,rotation,arm]=ok
            scores[group][arm]+=ok
            if group=="locator":subgroups[state][arm]+=ok
            if group=="released" and state==2:missing[arm]+=ok
            details.append(dict(group=group,id=ident,arm=arm,correct=bool(ok),expected=correct,actual=actual,receipt=pin))
    pairs={}
    for group in ("current","released"):
        domains={d for g,d,_,_,_ in points if g==group};assert len(domains)==6
        pairs[group]={a:sum(points[group,d,0,z,a]*points[group,d,1,z,a] for d in domains for z in range(3)) for a in DEV}
    grade=read(checked(reg["full_gate"]));historical={};diagnostic=[]
    for mode,g in grade["regimes"].items():
        raw=load(g["evidence"]);truth_by_key={(r["task"],r["arm"],r["seed"]):r for r in g["keys"]}
        for (t,a,s),base in truth_by_key.items():
            if a!="baseline":continue
            full=truth_by_key[t,"D_full",s]
            if base["correct"]!=full["correct"]:
                historical[f"{mode}-{t}-{s}"]=(mode,t,s,base,full,raw[t,"baseline",s][1],raw[t,"D_full",s][1])
    totals=defaultdict(Counter)
    for ident,(mode,task,seed,b,f,old_base,old_full) in historical.items():
        notes={};direction="harm" if b["correct"] else "gain"
        for arm in ("full","baseline","neutral_root","neutral_scope","neutral_both"):
            row,letter,complete,pin=native[ident,arm];assert complete and row["body"]["seed"]==seed
            if arm in ("full","baseline"):
                origin,expected=(old_full,f) if arm=="full" else (old_base,b)
                assert row["prompt"]==origin["prompt"] and row["body"]==origin["receipt"]["body"] and letter==expected["actual"]
            else:
                h0,a0,t0=view(old_full["prompt"],False);h1,a1,t1=view(row["prompt"],False)
                changes={"neutral_root":{"root":"registry/item"},"neutral_scope":{"scope":"item"},"neutral_both":{"root":"registry/item","scope":"item"}}[arm]
                assert (h0,t0)==(h1,t1) and a1==dict(a0,**changes)
                assert dict(row["body"],prompt=None)==dict(old_full["receipt"]["body"],prompt=None)
            ok=letter==f["expected"]
            totals[f"{mode}/{direction}/{arm}"].update(n=1,correct=int(ok),changed_from_full=int(letter!=f["actual"]))
            notes[arm]=dict(letter=letter,tokens=len(row["body"]["prompt"]),receipt=pin)
        diagnostic.append(dict(mode=mode,task=task,seed=seed,direction=direction,gold=f["expected"],base_raw=b["raw"],full_raw=f["raw"],conditions=notes))
    assert sum(r["direction"]=="harm" for r in diagnostic)==8 and len(diagnostic)==26
    criteria=dict(business_increases=sum(scores[g]["locator"]-scores[g]["ordinary"] for g in ("current","released"))>0,
        neither_business_set_declines=all(scores[g]["locator"]>=scores[g]["ordinary"] for g in ("current","released")),
        counterfactual_pairs_hold=all(y["locator"]>=y["ordinary"] for y in pairs.values()),
        missing_fields_hold=missing["locator"]>=missing["ordinary"],
        source_identity_holds=all(y["locator"]>=y["ordinary"] for y in subgroups.values()))
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),registered=end["registration"],sealed=sealed,
        interpreter=retry,worker_path_repair=path_correction,candidate=reg["candidate"],proposal=reg["proposal"],weight_sha256=reg["weight"],native_calls=len(native),
        independent_tokenizations=len(token_cache),developer_scores=scores,counterfactual_pairs=pairs,missing_fields=missing,
        identity_by_shape_and_field=subgroups,criteria=criteria,eligible_for_isolated_trial=all(criteria.values()),
        diagnostic_counts=totals,original_discordances=diagnostic,development_outputs=details,
        scope="Original interventions are descriptive for discordances. Reversible projection is qualified for a new experiment only if all development thresholds pass."))


if __name__=="__main__":print(verify())
