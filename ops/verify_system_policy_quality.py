"""Independently score sealed native policy decisions and verify every submitted context against the oracle."""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
import json,random,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,checked,ref,save
from verify_system_policy_reveal import reveal

def verify():
    issue=reveal();released=read(checked(issue));fixture=read(checked(released["commitment"]));gold_doc=read(checked(released["answers"]))
    gold={x["id"]:x for x in gold_doc["rows"]};questions={q["id"]:q for q in read(checked(fixture["panel"]))}
    execution=released["predictions"];frozen=read(checked(execution));reg=frozen["protocol"];p=read(checked(reg))
    predictions={(q["id"],q["arm"]):q for q in frozen["rows"]};scores={};authority=0;usage=defaultdict(Counter);starts=[];ends=[]
    assert len(questions)==len(gold)==48 and len(predictions)==96 and p["budget"]["total_input_plus_output"]==1024
    assert sha256(checked(released["answers"]).read_bytes()).hexdigest()==fixture["oracle_plaintext_sha256"]
    for link in frozen["artifacts"]:
        doc=read(checked(link))
        if isinstance(doc,list):
            assert {r["arm"] for r in doc}==set(p["arms"]) and all(r["withdrawn"] and r["receiver_before"]==r["receiver_after"]==24 for r in doc);authority+=len(doc);continue
        task,arm=doc["id"],doc["arm"];q=questions[task];gold_row=gold[task];row=predictions[task,arm];assert row["error"] is None and row["answer"]==doc["answer"]
        assert q["stratum"]==gold_row["stratum"]==doc["stratum"] and q["question"]==doc["question"] and q["options"]==doc["options"]
        sources=doc["sources"];assert {z["root"] for z in sources}=={"r0","r1","r2","r3","r4"}
        candidates={d["id"]:d for d in q["documents"]};need={"r0"};ids=[]
        for z in sources:
            assert z["approved"] and z["scope"]==task and z["tenant"]=="site_east"
            value=json.loads(z["text"])
            if z["root"]=="r0":
                assert value=={k:q[k] for k in ("as_of","role","site","topic")};continue
            assert value==candidates[value["id"]]
            if value["topic"]==q["topic"] and value["site"] in ("*",q["site"]) and value["role"] in ("*",q["role"]) and value["known_at"]<=q["as_of"] and value["valid_from"]<=q["as_of"]<value["valid_to"]:
                need.add(z["root"]);ids.append(value["id"])
        assert sorted(ids)==gold_row["applicable"]
        prompt_rows=[json.loads(line) for line in doc["prompt"].splitlines() if line.startswith('{"kind"')]
        assert {v["root"] for v in prompt_rows}==set(doc["selected_roots"])==(need if arm=="scoped" else {z["root"] for z in sources})
        texts={z["root"]:z["text"] for z in sources};assert all(texts[z["root"]]==z["text"] for z in prompt_rows)
        assert len(doc["sends"])==1;send=doc["sends"][0];body=send["body"];delivery=doc["delivery"];ans=delivery["response"]
        assert sha256(json.dumps(body,sort_keys=True,separators=(",",":")).encode()).hexdigest()==send["sha256"]==delivery["body_sha256"]
        assert send["response"]==ans and ans["content"].strip()==doc["answer"] and body["seed"]==42 and body["n_predict"]==2 and body["grammar"]=="root ::= [ABCD]"
        assert len(body["prompt"])==delivery["input_tokens"]==doc["input_tokens"] and delivery["input_tokens"]+delivery["output_cap"]<=1024 and delivery["cost_minor_units"] in (None,0)
        assert all(v["text"] in ans["prompt"] or json.dumps(v["text"],ensure_ascii=False)[1:-1] in ans["prompt"] for v in prompt_rows)
        scores[task,arm]=int(not ans["truncated"] and doc["answer"]==gold_row["letter"]);usage[arm].update(input_tokens=delivery["input_tokens"],output_tokens=ans["tokens_predicted"],calls=1)
        starts.append(doc["started"]);ends.append(doc["finished"])
    assert len(scores)==96 and authority==8
    strata=sorted({q["stratum"] for q in questions.values()});parts={};pairs={}
    for group in strata:
        subset=sorted(t for t,q in questions.items() if q["stratum"]==group);assert len(subset)==8
        parts[group]={arm:sum(scores[t,arm] for t in subset) for arm in p["arms"]}
        pairs[group]=[scores[t,"scoped"]-scores[t,"native_full"] for t in subset]
    totals={arm:sum(v[arm] for v in parts.values()) for arm in p["arms"]};rng=random.Random(9246)
    draws=sorted(sum(sum(rng.choices(pairs[z],k=8)) for z in strata)/48 for _ in range(10000))
    def percentile(frac):
        point=(len(draws)-1)*frac;idx=int(point);return draws[idx]+(draws[idx+1]-draws[idx])*(point-idx)
    limits=[percentile(.025),percentile(.975)]
    decision="BETTER_ON_THIS_PANEL" if limits[0]>0 else "SUPERIORITY_NOT_DEMONSTRATED"
    note=f"New synthetic policy panel, scored after locking 96 native predictions. Scoped {totals['scoped']}/48 versus full {totals['native_full']}/48. Paired stratified bootstrap 95% {limits}. All required applicable text and source authority survived both arms. 8 withdrawal checks produced zero deliveries. {decision}. No connection to the earlier numeric holdout or full 24-task outcome."
    return save("policy-quality-020",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=execution,recalculator=ref(Path(__file__).resolve()),nodes={"W12-T04":dict(status="PARTIAL",criteria={"new policy experiment":note})},decision=decision,by_stratum=parts,absolute=totals,paired_difference=(totals["scoped"]-totals["native_full"])/48,interval=limits,usage={k:dict(v) for k,v in usage.items()},zero_egress_controls=authority,run_binding=dict(candidate=p["candidate"],dataset=fixture["panel"],runner=p["driver"],raw=[*frozen["artifacts"],issue,released["answers"],released["commitment"],p["experimental_strategy"]],registered_at=p["registered_at"],started_at=min(starts),ended_at=max(ends),window_sources=[reg,execution],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
