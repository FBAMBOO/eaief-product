"""Independently score the 042 known-identity panel and decide whether to unlock fresh transfer."""
from collections import Counter,defaultdict
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
from random import Random
import re
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_identity_index_041 import cells,canon
from verify_identity_transfer_040 import derive
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042"
def expected_note(q,text,root):
    left,right=re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",q).groups()
    category="Final pair finding"
    matches=[];count=0
    for n,line in enumerate(text.splitlines(),1):
        if not line.startswith(category+" {"):continue
        entry=json.loads(line[len(category)+1:]);count+=1
        if set(entry["pair"])=={left,right}:
            literal=json.dumps(line,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e")
            matches.append(f'Document 1 ({json.dumps(root)}), line {n}: '+literal)
    pair=json.dumps(left)+" and "+json.dumps(right)
    if matches:return 'Source evidence for '+pair+' under '+json.dumps(category)+':\n'+'\n'.join(matches)
    label=category if count else category.lower()
    return 'No complete '+json.dumps(label)+' row names both '+pair+' in the supplied text of document 1 ('+json.dumps(root)+').'


def verify():
    seal=ref(AREA/"end.json");end=read(checked(seal));reg=read(checked(end["registration"]));plan=read(checked(reg["protocol"]))
    assert plan["scorer"]==ref(Path(__file__).resolve());checked(plan["candidate_module"]);checked(plan["worker"]);checked(plan["driver"])
    assert read(checked(plan["structure"]))["candidate"]==plan["candidate_module"]
    historical=read(checked(plan["historical_identity_end"]));priorreg=read(checked(historical["registration"]))
    descriptor=read(checked(reg["descriptor"]));assert priorreg["descriptor"]==reg["descriptor"]==plan["subject"] and descriptor["candidate"]==reg["candidates"]["036"]==plan["stock_package"]
    weight=Path(read(checked(descriptor["source"]))["cached"])
    with weight.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==descriptor["assets"]["weights"]==reg["weights"]
    t0=read(checked(end["started"]))["started"];assert t0>=plan["registered"]
    assert read(checked(reg["predecessor"]))["protocol"]==plan["prerequisite"]
    ranges=[]
    for pin in end["resources"]:
        resource=read(checked(pin));assert resource["model"]==reg["weights"] and resource["cpu_threads"]==8 and resource["before"]["ProcessId"]==resource["after"]["ProcessId"]
        ranges.append((resource["started"],resource["finished"]))
    ranges.sort();assert ranges and all(a[1]<=b[0] for a,b in zip(ranges,ranges[1:]))
    trial=cells([end["raw"]]);original=cells(read(checked(historical["versions"]["036"]))["raw"])
    pre=read(checked(reg["inputs"]));assert pre["protocol"]==reg["protocol"]
    packets={(v["id"],v["mode"],v["arm"],v["seed"]):v for v in read(checked(pre["inputs"]["identity"]))}
    qs={r["id"]:r for r in read(checked(plan["public"]))};assert len(qs)==24
    old_scores=read(checked(read(checked(plan["historical_identity_grade"]))["standard_score"]));old_items={(r["id"],r["mode"],r["arm"],r["seed"]):r for r in old_scores["items"]}
    gs={q["id"]:q for q in read(checked(read(checked(old_scores["oracle_release"]))["opened"]))["items"]}
    assert trial.keys()==original.keys()==packets.keys()==old_items.keys() and len(trial)==end["n"]==288
    vocab=vocabulary(weight)
    @lru_cache(maxsize=512)
    def ids(text):
        return json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=text.encode(),capture_output=True,check=True).stdout)
    details={};new_counts=Counter()
    for key,(r,h,begin,finish) in trial.items():
        i,m,a,s=key;old,oldhash,_,_=original[key];pkt=packets[key];q=qs[i];g=gs[i]
        assert oldhash==pkt["prior_raw"] and h!=oldhash and any(start<=begin<=finish<=stop for start,stop in ranges)
        raw=q["record"] if m=="free" else q["record"][:640];text=raw if a=="D_full" else "No retrieved records."
        opts=q["orders"][s-42];assert r["grant"]==old["grant"] and r["options"]==opts and len(r["documents"])==1
        doc=r["documents"][0];assert r["context"]["tenant"]==doc["tenant"]=="site_east" and doc["text"]==text
        assert r["documents"]==old["documents"] or all(doc[k]==old["documents"][0][k] for k in ("scope","root","kind","text","known","valid_from","valid_until","source_sha256","semantic_sha256","source_ref","evidence_ref","approved"))
        assert r["statements"]==(["SELECT body FROM records WHERE id='"+i+"'"] if a=="D_full" else [])
        assert r["withdrawal"]["owner_set_allow_false"] and r["withdrawal"]["before"]==r["withdrawal"]["after"]
        exp=old["prompt"]
        if a=="D_full":
            head,tail=exp.rsplit("\nOptions:\n",1);candidate=head+"\n"+expected_note(q["question"],text,doc["root"])+"\nOptions:\n"+tail
            if len(ids(candidate))<=1022:exp=candidate
        assert r["prompt"]==exp and sha256(exp.encode()).hexdigest()==pkt["prompt_sha256"] and (exp==old["prompt"])==pkt["identical"]
        b=r["receipt"]["body"];t=ids(exp);response=r["delivery"]["response"]
        assert r["submitted_tokens"]==len(t)==pkt["tokens"] and decode(t,vocab)==exp.encode() and len(t)+2<=1024
        assert b==dict(old["receipt"]["body"],prompt=t) and sha256(canon(b)).hexdigest()==pkt["expected_body"]==r["receipt"]["sha256"]==r["delivery"]["body_sha256"]
        assert response["prompt"]==exp and Path(response["model"]).samefile(weight) and response["tokens_evaluated"]==len(t) and 0<response["tokens_predicted"]<=2
        letter=response["content"].strip();actual=opts["ABC".index(letter)] if letter in ("A","B","C") and not response["truncated"] else None
        gold=derive(q["question"],raw,opts);assert gold==g["target"]==old_items[key]["target"]
        yes,y,no,n,unknown=re.findall(r"'([^']+)'",q["question"]);meaning={y:"same",n:"different",unknown:"unassessed",None:"not_scored"}
        details[key]=dict(id=i,mode=m,arm=a,seed=s,state=g["state"],family=g["pair"],answer=actual,semantic=meaning[actual],target=gold,
                     correct=actual==gold,old_correct=old_items[key]["actual"]==gold,old_native=oldhash,fresh_native=h,raw_changed=not pkt["identical"])
        new_counts["changed" if not pkt["identical"] else "same_input_freshly_run"]+=1
    regimes={}
    for mode in ("fixed","free"):
        by_group=defaultdict(Counter);pairs=Counter();cluster=Counter();reversals=defaultdict(dict);coverage=Counter()
        for i,q in qs.items():
            group=gs[i]["state"];fam=gs[i]["pair"]
            for s in (42,43,44):
                a=details[i,mode,"D_full",s];b=details[i,mode,"baseline",s];f=a["correct"];base=b["correct"]
                by_group[group].update(n=1,full=int(f),baseline=int(base),old_full=int(a["old_correct"]),restored=int(f and not a["old_correct"]),lost=int(a["old_correct"] and not f))
                by_group[group]["response_"+a["semantic"]]+=1
                pairs["both" if f and base else "gained" if f else "lost" if base else "neither"]+=1
                cluster[fam]+=int(f)-int(base);reversals[fam,s][group]=f
        for (fam,s),states in reversals.items():coverage[fam]+=int(states["same"] and states["different"])
        nums=[cluster[k] for k in sorted(cluster)];assert len(nums)==6
        rng=Random(9246);boot=sorted(sum(rng.choices(nums,k=6)) for _ in range(10000));lo,hi=boot[249],boot[9749]
        regimes[mode]=dict(n=72,full=sum(v["full"] for v in by_group.values()),baseline=sum(v["baseline"] for v in by_group.values()),
            ci95=[lo/72,hi/72],delta=sum(nums)/72,noninferior=100*lo>=-5*72,opposite_both_correct=sum(coverage.values()),opposites=18,
            opposite_coverage_by_family=coverage,all_families_show_opposites=len(coverage)==6 and min(coverage.values())>=1,groups=by_group,paired=pairs)
    ordinary=read(checked(reg["original"]));assert ordinary["protocol"]==reg["protocol"] and ordinary["physical_model_calls_reused"]==288
    qualified=ordinary["all_noninferior"] and all(x["noninferior"] and x["all_families_show_opposites"] for x in regimes.values())
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),protocol=reg["protocol"],native=seal,subject=reg["descriptor"],
        module=plan["candidate_module"],normal_original=reg["original"],fresh_commitment=plan["fresh_commitment"],physical_development_requests=288,
        input_changes=new_counts,regimes=regimes,eligible_for_fresh_blind=qualified,keys=list(details.values()),formal_accepted=False))

if __name__=="__main__":print(verify())
