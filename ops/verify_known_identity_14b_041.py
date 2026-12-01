"""Audit all fresh 14B identity decisions against the source register and sealed branch rule."""
from collections import Counter,defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_identity_index_041 import canon,cells
from verify_identity_transfer_040 import derive
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041/identity-14b"


def verify():
    seal=ref(AREA/"end.json");end=read(checked(seal));reg=read(checked(end["registration"]));p=read(checked(reg["protocol"]));desc=read(checked(p["subject"]))
    assert p["scorer"]==ref(Path(__file__).resolve());checked(p["program"]);checked(p["worker"]);checked(p["original_worker"])
    assert reg["descriptor"]==p["subject"] and reg["candidates"]=={"036":p["candidate"]} and p["candidate"]==desc["candidate"] and reg["weights"]==desc["assets"]["weights"]
    assert desc["adapter"]==reg["model_adapter"]==p["adapter"];checked(p["adapter"]);checked(p["asset_review"])
    start=read(checked(end["started"]));live=read(checked(end["os_receiver"]))
    assert start["registration"]==live["registration"]==end["registration"] and reg["registered_at"]<=start["started"]<=live["at"]<=end["sealed_at"]
    assert [live["flags"][k] for k in ("--host","-np","-t","-tb","-c")]==["127.0.0.1","1","8","8","1025"]
    flags=[]
    for name,gate in reg["gates"].items():
        r=read(checked(gate["review"]));assert r["seal"]==gate["raw"] and r["descriptor"]==p["subject"] and r["program"]==p["upstream_reviewer"]
        assert r["all_noninferior"]==all(gate["flags"].values())
        for m in ("fixed","free"):
            expected=r["regimes"][m]["noninferior"] if name=="original" else r["comparisons"][m]["contrasts"]["036_retrieval"]["noninferior"]
            assert gate["flags"][m]==expected;flags.append(expected)
    branch="all_24" if all(flags) else "other_6"
    assert len(flags)==4 and reg["branch"]==branch and reg["public"]==p["public_branches"][branch]
    parts=[read(checked(x)) for x in read(checked(desc["source"]))["parts"]]
    for part,d in zip(parts,desc["shards"],strict=True):
        f=Path(part["path"]);assert f.name==d["filename"] and f.stat().st_size==d["bytes"]==part["bytes"]
        with f.open("rb") as h:assert file_digest(h,"sha256").hexdigest()==d["sha256"]==part["sha256"]
    weight=Path(parts[0]["path"]);assert weight.samefile(live["weight"])
    assert sha256("".join(x["sha256"] for x in parts).encode()).hexdigest()==reg["weights"]
    prior=read(checked(p["history"]));prev=cells(read(checked(prior["versions"]["036"]))["raw"])
    oldgrade=read(checked(read(checked(p["history_score"]))["standard_score"]))
    olditems={(v["id"],v["mode"],v["arm"],v["seed"]):v for v in oldgrade["items"]}
    items=read(checked(read(checked(oldgrade["oracle_release"]))["opened"]))["items"]
    expected_q={v["id"] for v in items if branch=="all_24" or v["state"]=="other_pair"}
    gs={v["id"]:v for v in items};qs={q["id"]:q for q in read(checked(reg["public"]))}
    original_q={q["id"]:q for q in read(checked(p["original_public"]))}
    assert set(qs)==expected_q and all(q==original_q[i] for i,q in qs.items())
    with closing(sqlite3.connect(checked(reg["source"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert dict(db.execute("select id,body from records"))=={i:q["record"] for i,q in original_q.items()}
    actual=cells([end["raw"]]);keys={(i,m,a,s) for i in qs for m in ("fixed","free") for a in ("baseline","D_full") for s in (42,43,44)}
    assert actual.keys()==keys and len(keys)==reg["n"]==end["n"]==p["cases"][branch]
    vocab=vocabulary(weight)
    @lru_cache(maxsize=384)
    def ids(prompt):
        o=subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True)
        return json.loads(o.stdout)
    results={};details=[]
    for k,(r,h,t,u) in actual.items():
        i,m,a,s=k;oldrow,oldhash,_,_=prev[k];oldres=olditems[k];q=qs[i];opts=q["orders"][s-42];g=gs[i]
        assert t>=start["started"] and t<=u<=end["sealed_at"] and h!=oldhash==oldres["raw"]
        raw=q["record"] if m=="free" else q["record"][:640];text=raw if a=="D_full" else "No retrieved records."
        assert r["statements"]==(["SELECT body FROM records WHERE id='"+i+"'"] if a=="D_full" else [])
        assert len(r["documents"])==1 and r["context"]["tenant"]=="site_east"
        doc=r["documents"][0];assert doc["text"]==text and (doc["scope"],doc["root"],doc["approved"],doc["known"],doc["valid_from"],doc["valid_until"],doc["tenant"])==(i,"snapshot/"+i,True,1,1,40,"site_east")
        assert all(doc[x]==oldrow["documents"][0][x] for x in ("source_sha256","semantic_sha256","evidence_ref","source_ref"))
        assert r["options"]==oldrow["options"]==opts and r["grant"]==oldrow["grant"] and r["prompt"]==oldrow["prompt"]
        assert (r["grant"]["token_budget"],r["grant"]["output_cap"])==(1024,2) and r["withdrawal"]["owner_set_allow_false"] and r["withdrawal"]["before"]==r["withdrawal"]["after"]
        tokens=ids(r["prompt"]);assert len(tokens)==r["submitted_tokens"] and decode(tokens,vocab)==r["prompt"].encode()
        target=derive(q["question"],raw,opts);assert target==g["target"]==oldres["target"]
        if r["delivery"] is None:
            assert r["receipt"] is None and len(tokens)+2>1024;selection=None
        else:
            native=r["delivery"]["response"];b=r["receipt"]["body"]
            assert native["prompt"]==r["prompt"] and tokens==b["prompt"] and Path(native["model"]).samefile(weight) and not Path(native["model"]).samefile(oldrow["delivery"]["response"]["model"])
            assert {k:v for k,v in b.items() if k!="prompt"}=={"seed":s,"temperature":0,"grammar":"root ::= [ABC]","stop":["\n"],"cache_prompt":False,"n_predict":2}
            assert sha256(canon(b)).hexdigest()==r["receipt"]["sha256"]==r["delivery"]["body_sha256"]
            assert native["tokens_evaluated"]==len(tokens) and len(tokens)+2<=1024 and 0<native["tokens_predicted"]<=2
            raw_choice=native["content"].strip();selection=opts["ABC".index(raw_choice)] if raw_choice in ("A","B","C") and not native["truncated"] else None
        same,y,different,n,missing=re.findall(r"'([^']+)'",q["question"])
        semantic={y:"same",n:"different",missing:"unassessed",None:"not_scored"}
        result=dict(id=i,mode=m,arm=a,seed=s,state=g["state"],family=g["pair"],gold=target,decision=selection,meaning=semantic[selection],
                    previous_7b=oldres["actual"],correct=selection==target,old_correct=oldres["actual"]==target,fresh_native=r["delivery"] is not None,
                    submitted_tokens=len(tokens),raw=h,previous_7b_raw=oldhash)
        results[k]=result;details.append(result)
    regimes={}
    for m in ("fixed","free"):
        populations=defaultdict(Counter);outcomes=defaultdict(Counter);paired=Counter();nums=Counter();both=defaultdict(dict);position=Counter()
        for i,q in qs.items():
            g=gs[i];state=g["state"]
            for s in (42,43,44):
                full,base=(results[i,m,a,s] for a in ("D_full","baseline"));a,b=full["correct"],base["correct"]
                assert full["fresh_native"] and base["fresh_native"]
                populations[state].update(n=1,full=int(a),baseline=int(b),old_full=int(full["old_correct"]),old_base=int(base["old_correct"]),
                    recovered_old_errors=int(a and not full["old_correct"]),lost_old_correct=int(full["old_correct"] and not a))
                outcomes[state][full["meaning"]]+=1;nums[g["pair"]]+=int(a)-int(b);both[g["pair"],s][state]=a
                paired["both" if a and b else "gained" if a else "lost" if b else "neither"]+=1
                position["ABC"[q["orders"][s-42].index(g["target"])]]+=1
        den=len(qs)*3;counts=[nums[k] for k in sorted(nums)]
        assert len(counts)==6 and all(v==len(qs) for v in position.values()) and set(position)==set("ABC")
        agg=dict(n=den,full=sum(x["full"] for x in populations.values()),baseline=sum(x["baseline"] for x in populations.values()),
            historical_7b_full=sum(x["old_full"] for x in populations.values()),by_state=populations,full_output_meaning=outcomes,paired=paired,
            raw_delta=sum(counts)/den,whole_panel_lower_bound=None,whole_panel_noninferior=None,paired_opposites_correct=None)
        if branch=="all_24":
            rng=random.Random(9246);draws=sorted(sum(rng.choices(counts,k=6)) for _ in range(10000))
            agg.update(whole_panel_lower_bound=draws[249]/den,whole_panel_ci95=[draws[249]/den,draws[9749]/den],
                whole_panel_noninferior=100*draws[249]>=-5*den,paired_opposites_correct=sum(v["same"] and v["different"] for v in both.values()))
        regimes[m]=agg
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),protocol=reg["protocol"],native=seal,subject=reg["descriptor"],
        branch=branch,regimes=regimes,physical_requests=sum(r["fresh_native"] for r in details),logical_keys=len(details),old_receipts_reused=0,
        original_7b_score=p["history_score"],all_noninferior=(all(v["whole_panel_noninferior"] for v in regimes.values()) if branch=="all_24" else None),
        entries=details,scope="Previously issued 040 identity questions. Targeted branch reports its six other-pair cases only; neither branch grants F4."))


if __name__=="__main__":print(verify())
