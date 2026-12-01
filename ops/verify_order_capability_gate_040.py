"""Recompute original source SQL, literal 7B wire, unchanged baseline and clustered gate."""
from collections import Counter
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_gate_031 import ARM,MODES,SEEDS,interval,connection,load,score
from verify_system_retrieval_gate_036 import inspect,expected_swap
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

HERE=OUT.parent/"remediation-040/order-capability"
CAP=OUT.parent/"remediation-037/model-capability"

def verify():
    seal=ref(HERE/"gate/end.json");end=read(checked(seal));reg=read(checked(end["registration"]))
    subject=read(checked(reg["descriptor"]));supply=read(checked(subject["source"]));model=Path(supply["cached"])
    assert reg["candidate"]==end["candidate"]==subject["candidate"]==ref(OUT.parent/"release-036/candidate/EAIEF-REF.zip")
    before=read(checked(reg["previous_gate"]));anchor=read(CAP/"review/overall-gate.json")
    assert anchor["raw"]==reg["previous_gate"] and anchor["model_sha256"]==subject["assets"]["weights"]==reg["research_model_sha256"]
    with model.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==anchor["model_sha256"]
    grade=read(checked(reg["development"]))
    assert reg["scorer"]==ref(Path(__file__).resolve()) and reg["development_eligible"]==grade["eligible"]==all(grade["criteria"].values())
    assert reg["scope"]==("QUALIFICATION" if grade["eligible"] else "DIAGNOSTIC_REPLAY_ONLY") and subject["previous_descriptor"]==anchor["descriptor"]
    with ZipFile(checked(end["candidate"])) as z:
        assert sha256(z.read("tests/context/native_model.py")).hexdigest()==subject["native_host_member"]
    vocab=vocabulary(model);meta=read(checked(reg["public_metadata"]));recipe=runpy.run_path(str(checked(reg["source_builder"])))["packet"]
    @lru_cache(maxsize=512)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True).stdout)
    regimes={};spans=[];resources=[];sample=ref(HERE/"gate/operating-system-receiver.json");observed=read(checked(sample))
    assert observed["subject"]==reg["descriptor"] and observed["registration"]==end["registration"]
    sampled=False
    from verify_system_reuse import digest
    for mode in MODES:
        p=read(checked(reg["sources"][mode]["parent"]))
        assert "10000 bootstrap repetitions seeded 9246" in p["rule"] and "at least -0.05" in p["rule"]
        assert p["cost_ceiling"]==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        tasks=sorted(read(checked(p["population"]))["task_ids"]);gold=read(checked(p["preexisting_key"]))
        official={t["id"]:t["expected"] for t in read(checked(p["standard"]))["tasks"]}
        old=load(before["regimes"][mode]["rows"]);now=load(end["regimes"][mode]["rows"])
        assert set(old)==set(now)=={(t,a,s) for t in tasks for a in ARM for s in SEEDS}
        sources=end["regimes"][mode]["sources"];assert [s["sha256"] for s in sources]==[s["sha256"] for s in before["regimes"][mode]["sources"]]
        witnesses={};sql_count=0
        with connection(checked(p["synthetic_sources"])) as db:
            for pin in sources:
                for m in read(checked(pin)):
                    task,a=m["task"],m["variant"];sql=[];db.set_trace_callback(sql.append)
                    fragments,pins,operations=recipe(db,task,meta[task]["prompt"],meta[task]["domains"],a)
                    db.set_trace_callback(None);assembled="\n".join(fragments);text=(assembled[:640] if mode=="fixed" else assembled) or "No retrieved records."
                    assert len(sql)==m["sql_statements"] and bool(sql)==(a=="D_full") and all(x.lstrip().lower().startswith("select") for x in sql)
                    assert m["source_length"]==len(assembled) and m["delivered_text_sha256"]==digest(text.encode()) and pins==m["source_pins"] and operations==m["operations"]
                    witnesses[task,a]=(text,pins,operations,len(assembled));sql_count+=len(sql)
        assert len(witnesses)==48
        local=[]
        for path in sorted((HERE/"gate"/mode).glob("resources-*.json")):
            z=read(path);assert z["model"]==anchor["model_sha256"] and z["cpu_threads"]==8 and z["before"]["ProcessId"]==z["after"]["ProcessId"]
            local.append((z["started"],z["finished"]));resources.append(ref(path))
            if z["before"]["ProcessId"]==observed["receiver"]["pid"] and z["started"]<=observed["at"]<=z["finished"]:sampled=True
        assert local;spans.extend(local);counts=Counter();points={};prior_points={};details=[];metrics=Counter()
        for k,(h,r,began,finished) in sorted(now.items()):
            t,a,s=k;oldhash,org,_,_=old[k];q=meta[t]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
            assert reg["registered_at"]<=began<=finished<=end["finished"]
            assert all(r[f]==org[f] for f in ("evidence","options","operations","source_pins","source_length"))
            [doc]=r["evidence"];assert (doc["text"],r["source_pins"],r["operations"],r["source_length"])==witnesses[t,a]
            assert doc["scope"]==t+"."+a and doc["approved"] and doc["source_sha256"]==doc["evidence_ref"]["id"]
            inspect("036",r["prompt"],doc,q,r["options"])
            assert expected_swap(org["prompt"])==r["prompt"]
            expected=gold[t][str(s)];assert r["options"]["ABC".index(expected)]==official[t]
            letter,correct,used,produced=score(r,k,expected);oldletter,oldcorrect,_,_=score(org,k,expected)
            body=r["receipt"]["body"];prior=org["receipt"]["body"];native=ids(r["prompt"]);obs=r["delivery"]["response"]
            assert dict(body,prompt=None)==dict(prior,prompt=None) and body["prompt"]==native and decode(native,vocab)==r["prompt"].encode()
            assert Path(obs["model"]).samefile(model) and obs["prompt"]==r["prompt"] and obs["tokens_evaluated"]==len(native)==used and used+2<=1024
            assert any(begin<=began<=finished<=last for begin,last in local) and not obs["truncated"]
            if a=="baseline":assert r["prompt"]==org["prompt"] and body==prior and (letter,correct)==(oldletter,oldcorrect)
            points[k]=int(correct);prior_points[k]=int(oldcorrect);counts[a]+=int(correct);metrics.update(sent=1,untruncated=1,scoped=int(r["prompt"]!=org["prompt"]))
            details.append(dict(task=t,arm=a,seed=s,expected=expected,actual=letter,correct=bool(correct),prior_actual=oldletter,prior_correct=bool(oldcorrect),raw=h,parent_raw=oldhash,input_tokens=used,output_tokens=produced))
        diffs=[sum(points[t,"D_full",s]-points[t,"baseline",s] for s in SEEDS)/3 for t in tasks];ci=interval(diffs)
        lost=[[t,s] for t in tasks for s in SEEDS if points[t,"baseline",s] and not points[t,"D_full",s]]
        gained=[[t,s] for t in tasks for s in SEEDS if points[t,"D_full",s] and not points[t,"baseline",s]]
        def state(values,t,s):
            full,base=values[t,"D_full",s],values[t,"baseline",s]
            return "both" if full and base else "gain" if full else "harm" if base else "neither"
        transitions=[dict(task=t,seed=s,previous=state(prior_points,t,s),current=state(points,t,s)) for t in tasks for s in SEEDS]
        regimes[mode]=dict(transitions=transitions,transition_counts=Counter(r["previous"]+"_to_"+r["current"] for r in transitions),arm_scores=counts,per_arm=72,paired_accuracy_difference=sum(diffs)/24,paired_ci95=ci,noninferior=ci[0]>=-.05,harms=lost,gains=gained,evidence=end["regimes"][mode]["rows"],sql_statements=sql_count,native=metrics,keys=details)
    spans.sort();assert sampled and all(x[1]<=y[0] for x,y in zip(spans,spans[1:]))
    return immutable(HERE/"review/overall-gate.json",dict(program=ref(Path(__file__).resolve()),sealed=seal,registration=end["registration"],candidate=end["candidate"],descriptor=reg["descriptor"],model_sha256=anchor["model_sha256"],regimes=regimes,resources=resources,observed_receiver=sample,method_scope=reg["scope"],development_eligible=grade["eligible"],eligible_for_formal_handoff=grade["eligible"] and all(r["noninferior"] for r in regimes.values()),margin=-.05,all_noninferior=all(r["noninferior"] for r in regimes.values())))

if __name__=="__main__":print(verify())

