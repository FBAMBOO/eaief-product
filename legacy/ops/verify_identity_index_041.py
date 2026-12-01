"""Independently verify all known identity outcomes, authorized source data, and line-index receipts."""
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest, sha256
import json
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_identity_transfer_040 import derive
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary, decode
from verify_system_reuse import OUT, read, ref, checked
from verify_system_root_causes_025 import immutable

AREA=OUT.parent / "remediation-041/identity-regression"
FIELDS=("tenant","scope","kind","text","unit","root","approved","known","valid_from","valid_until")


def canon(v):
    return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def cells(pins):
    rows={}
    for pin in pins:
        with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            for i,m,a,s,t,u,b,h in db.execute("select * from cells"):
                assert sha256(b).hexdigest()==h and (i,m,a,s) not in rows
                rows[i,m,a,s]=json.loads(b),h,t,u
    return rows


def independent_index(question,document):
    left,right=re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",question).groups()
    labeled=0;matched=[]
    for n,l in enumerate(document.splitlines(),1):
        head,sep,body=l.partition(" {")
        if not sep or head!="Final pair finding":continue
        try: parsed=json.loads("{"+body)
        except (ValueError,RecursionError):continue
        labeled+=1
        if {left,right}<=set(parsed["pair"]):matched.append(n)
    if not labeled:return None
    return [{"document":1,"label":"Final pair finding","labeled":labeled,"matched_lines":matched}]


def verify():
    endpin=ref(AREA/"end.json");end=read(checked(endpin));reg=read(checked(end["registration"]));start=read(checked(end["start"]))
    assert reg["scorer"]==ref(Path(__file__).resolve()) and reg["registered_at"]<=start["started"]<=end["sealed_at"]
    assert start["registration"]==end["registration"] and start["predecessor"]["path"]==reg["predecessor"]
    checked(start["predecessor"])
    for k in ("program","generated_worker","parent_worker","normal_runner","historical_review"):checked(reg[k])
    for k in reg["source_programs"].values():checked(k)
    history=read(checked(reg["history"]));oldreg=read(checked(reg["history_registration"]));older=read(checked(history["versions"]["036"]))
    assert history["registration"]==reg["history_registration"] and oldreg["descriptor"]==reg["descriptor"]
    assert oldreg["candidates"]["036"]==reg["candidates"]["041"] and oldreg["source"]==reg["source"]
    subject=read(checked(reg["descriptor"]));weight=Path(read(checked(subject["source"]))["cached"])
    with weight.open("rb") as handle:assert file_digest(handle,"sha256").hexdigest()==subject["assets"]["weights"]==reg["weights"]
    assert (subject["cpu_threads"],subject["batch_threads"],subject["parallel_receivers"],subject["input_plus_output_tokens"],subject["output_tokens"])==(8,8,1,1024,2)
    windows=[]
    for pin in end["resources"]:
        r=read(checked(pin));assert r["model"]==reg["weights"] and r["cpu_threads"]==8 and r["before"]["ProcessId"]==r["after"]["ProcessId"]
        windows.append((r["started"],r["finished"]))
    windows.sort();assert windows and all(a[1]<=b[0] for a,b in zip(windows,windows[1:]))
    vocab=vocabulary(weight)
    @lru_cache(maxsize=660)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True).stdout)
    qs={r["id"]:r for r in read(checked(reg["public"]))}
    with closing(sqlite3.connect(checked(reg["source"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert dict(db.execute("select id,body from records"))=={k:q["record"] for k,q in qs.items()}
    prior=read(checked(reg["historical_review"]));scores=read(checked(prior["standard_score"]))
    released=read(checked(read(checked(scores["oracle_release"]))["opened"]));gold={r["id"]:r for r in released["items"]}
    old_by_key={(r["id"],r["mode"],r["arm"],r["seed"]):r for r in scores["items"]}
    old=cells(older["raw"]);fresh=cells([end["raw"]]);packets={(k["id"],k["mode"],k["arm"],k["seed"]):k for k in read(checked(reg["packets"]))}
    expected={(i,m,a,s) for i in qs for m in ("fixed","free") for a in ("D_full","baseline") for s in (42,43,44)}
    assert len(expected)==288 and set(old)==set(packets)==set(old_by_key)==expected and set(fresh)=={k for k,v in packets.items() if v["changed"]}
    assert len(fresh)==end["new_native"] and end["old_exact"]==len(expected)-len(fresh)
    items={};changes=Counter();lookup=defaultdict(Counter)
    for key,pkt in packets.items():
        i,m,a,s=key;q=qs[i];g=gold[i];b,orig,_,_=old[key]
        changed=key in fresh
        row,h,t,u=fresh[key] if changed else old[key]
        assert pkt["changed"]==changed and pkt["old_raw"]==orig==old_by_key[key]["raw"]
        options=q["orders"][s-42];record=q["record"] if m=="free" else q["record"][:640]
        text=record if a=="D_full" else "No retrieved records."
        assert row["options"]==b["options"]==row["grant"]["choice_options"]==options
        assert row["grant"]==b["grant"] and row["grant"]["token_budget"]==1024 and row["grant"]["output_cap"]==2
        assert len(row["documents"])==1 and row["statements"]==b["statements"]
        assert row["statements"]==(["SELECT body FROM records WHERE id='"+i+"'"] if a=="D_full" else [])
        doc=row["documents"][0];assert all(doc[k]==b["documents"][0][k] for k in FIELDS)
        assert doc["text"]==text and (doc["root"],doc["scope"],doc["tenant"],doc["valid_from"],doc["known"],doc["valid_until"],doc["approved"])==("snapshot/"+i,i,"A",1,1,40,True)
        prior_body=b["receipt"]["body"];body=row["receipt"]["body"]
        assert sha256(canon(prior_body)).hexdigest()==b["delivery"]["body_sha256"]==b["receipt"]["sha256"]==pkt["prior_body"]
        assert sha256(canon(body)).hexdigest()==row["delivery"]["body_sha256"]==row["receipt"]["sha256"]==pkt["body_sha256"]
        controls={"n_predict":2,"cache_prompt":False,"temperature":0,"seed":s,"grammar":"root ::= [ABC]","stop":["\n"]}
        assert {k:v for k,v in body.items() if k!="prompt"}=={k:v for k,v in prior_body.items() if k!="prompt"}==controls
        index=independent_index(q["question"],text)
        prompt=b["prompt"]
        if index:
            head,tail=prompt.rsplit("\nOptions:\n",1)
            addition="Source row index (literal co-occurrence only): "+json.dumps(index,separators=(",",":"),ensure_ascii=True)
            with_note=head+"\n"+addition+"\nOptions:\n"+tail
            if len(ids(with_note))<=1022:prompt=with_note
        assert prompt==row["prompt"] and (prompt!=b["prompt"])==changed and sha256(prompt.encode()).hexdigest()==pkt["prompt_sha256"]
        tokens=ids(prompt);resp=row["delivery"]["response"]
        assert decode(tokens,vocab)==prompt.encode() and tokens==body["prompt"] and len(tokens)==pkt["tokens"]==row["submitted_tokens"]==resp["tokens_evaluated"]
        assert resp["prompt"]==prompt and Path(resp["model"]).samefile(weight) and len(tokens)+2<=1024 and not resp["truncated"] and 0<resp["tokens_predicted"]<=2
        if changed:
            assert any(lo<=t<=u<=hi for lo,hi in windows) and row["withdrawal"]["owner_set_allow_false"] and row["withdrawal"]["before"]==row["withdrawal"]["after"]
        else:
            assert canon(body)==canon(prior_body) and h==orig and row["withdrawal"]["denied"]
        actual=options["ABC".index(resp["content"].strip())];target=derive(q["question"],record,options)
        assert target==g["target"]==old_by_key[key]["target"]
        items[key]=dict(id=i,mode=m,arm=a,seed=s,target=target,actual=actual,old=old_by_key[key]["actual"],
                        matched=index[0]["matched_lines"] if index else None,changed=changed,raw=h,prior_raw=orig,state=g["state"],family=g["pair"])
        if changed:changes[m+"/"+a]+=1
        lookup[m+"/"+g["state"]]["indexed" if changed else "unchanged"]+=1
    regimes={}
    for m in ("fixed","free"):
        states=defaultdict(Counter);family=Counter();positions=Counter();paired=Counter();opponents=defaultdict(dict);transition=Counter()
        for i,q in qs.items():
            g=gold[i]
            for s in (42,43,44):
                full=items[i,m,"D_full",s];base=items[i,m,"baseline",s]
                f=full["actual"]==g["target"];b=base["actual"]==g["target"];was=full["old"]==g["target"]
                positions["ABC"[q["orders"][s-42].index(g["target"])]]+=1
                states[g["state"]].update(n=1,full=int(f),baseline=int(b),old_full=int(was),gain=int(f and not b),harm=int(b and not f),
                    changed=int(full["changed"]),repaired=int(f and not was),regressed=int(was and not f))
                family[g["pair"]]+=int(f)-int(b);opponents[g["pair"],s][g["state"]]=f
                paired["both" if f and b else "gained" if f else "lost" if b else "neither"]+=1
                transition["repaired" if f and not was else "regressed" if was and not f else "same_correct" if f else "same_wrong"]+=1
        nums=[family[k] for k in sorted(family)];assert len(nums)==6 and positions==dict.fromkeys("ABC",24)
        rng=random.Random(9246);draws=sorted(sum(rng.choices(nums,k=6)) for _ in range(10000));low,hi=draws[249],draws[9749]
        regimes[m]=dict(n=72,full=sum(v["full"] for v in states.values()),baseline=sum(v["baseline"] for v in states.values()),
            old_full=sum(v["old_full"] for v in states.values()),by_state=states,compared_with_036=transition,paired=paired,
            num=nums,ci_numerators=[low,hi],ci95=[low/72,hi/72],delta=sum(nums)/72,noninferior=100*low>=-5*72,
            paired_opposites_correct=sum(v["same"] and v["different"] for v in opponents.values()),paired_opposites=18)
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),end=endpin,registration=end["registration"],
        logical=288,new_native=len(fresh),old_exact=288-len(fresh),changed_by_mode_arm=changes,
        all_noninferior=all(v["noninferior"] for v in regimes.values()),regimes=regimes,keys=list(items.values()),
        scope="Previously exposed identity questions; same-product original receipts reused only under exact matching. Research regression, separate from fresh business validation and F4."))


if __name__=="__main__":print(verify())
