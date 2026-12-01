"""Independently score all fixed-budget native model selections, retaining each shard's denominator."""
from collections import Counter,defaultdict
from contextlib import closing
import json
from pathlib import Path
import random
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,ref,checked,digest,save

def verify():
    folder=OUT.parent/"evaluation/decision-matrix"
    register=ref(folder/"protocol.json");execution=ref(folder/"result.json")
    p=read(checked(register));r=read(checked(execution)); amendment=read(folder/"runtime.json")
    assert amendment["protocol"]==register and r["protocol"]==register
    checked(amendment["driver"]);checked(amendment["original"])
    dataset={t["id"]:t for t in read(checked(p["standard"]))["tasks"]}
    frozen=read(checked(p["answer_key"]));population=read(checked(p["population"]))
    expected={(t,a,s) for t in dataset for a in population["variants"] for s in population["seeds"]}
    grade={}; arms=Counter(); shard=Counter(); started=[];cost=Counter()
    for link in r["rows"]:
        with closing(sqlite3.connect(checked(link).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            for task,arm,seed,beg,end,raw,pin in db.execute("select * from cells"):
                key=(task,arm,seed); assert key not in grade and digest(raw)==pin and amendment["registered_at"]<=beg<=end<=r["finished"]
                v=json.loads(raw); source=dataset[task]
                assert v["options"].count(source["expected"])==1
                independently_expected="ABC"[v["options"].index(source["expected"])]
                assert independently_expected==frozen[task][str(seed)]
                receipt=v["receipt"];delivery=v["delivery"];body=receipt["body"];response=delivery["response"]
                assert digest(json.dumps(body,sort_keys=True,separators=(",",":")).encode())==receipt["sha256"]==delivery["body_sha256"]
                assert body["seed"]==response["generation_settings"]["seed"]==seed
                assert len(body["prompt"])==delivery["input_tokens"] and len(body["prompt"])+body["n_predict"]<=p["budget"]["context_tokens"]
                assert response["tokens_predicted"]<=body["n_predict"]==2 and all(len(item["text"])<=640 for item in v["evidence"])
                observed=response["content"].strip()
                grade[key]=int(observed==independently_expected); arms[arm]+=grade[key];shard[task]+=grade[key]
                cost[arm]+=delivery["input_tokens"];started.append(beg)
    assert set(grade)==expected and len(grade)==1008 and dict(arms)==r["correct"] and len(dataset)==24
    deltas=[sum(grade[t,"D_full",s]-grade[t,"baseline",s] for s in population["seeds"])/3 for t in sorted(dataset)]
    rng=random.Random(9246);draw=sorted(sum(rng.choices(deltas,k=24))/24 for _ in range(10000))
    interval=[draw[249],draw[9749]]
    assert interval==r["full_minus_baseline_95"] and interval[0]<-.05
    cards=read(ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json")["tasks"]
    nodes={}
    for c in cards:
        if "benchmark_shard" not in c:continue
        t=c["benchmark_shard"]["task_id"]
        if c["id"]=="W12-B02":continue  # Its full business-path evidence is independently registered.
        nodes[c["id"]]={"status":"PARTIAL","criteria":{"run_population":f"42/42 distinct {t} decision keys, {shard[t]}/42 matching the prespecified business answer. Input/output and seed reconciled with each native call.",
            "scope":"The model evaluated three listed choices. Executing the selected business workflow and verifying its downstream postcondition are outside this subtest."}}
    comparison={"population":"1008/1008 raw fixed-budget choice rows matched original dataset/seed oracle; 24 task strata, 42 keys per task.",
        "comparison":"D_full 32/72 against baseline 34/72; paired 95% CI [-0.125,0.05556] crosses zero and the -0.05 margin.",
        "scope":"Choice correctness is a bounded diagnostic. This result does not close missing live business effects, native specialist cases or the separate blind-holdout conditions."}
    nodes["W12-T04"]={"status":"PARTIAL","criteria":comparison}
    nodes["W12-F21"]={"status":"PARTIAL","criteria":comparison}
    nodes["W12-F22"]={"status":"PARTIAL","criteria":comparison}
    return save("choices",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=register,execution=execution,recalculator=ref(Path(__file__).resolve()),nodes=nodes,correct=dict(arms),correct_per_shard=dict(shard),
        input_tokens_per_arm=dict(cost),D_full_minus_baseline_ci=interval, formal_whole_business_keys_added=0,
        run_binding=dict(candidate=p["candidate"],dataset=p["standard"],runner=amendment["driver"],raw=r["rows"]+[p["answer_key"]],registered_at=p["registered_at"],
            started_at=min(started),ended_at=r["finished"],window_sources=[register,ref(folder/"runtime.json"),execution,*r["rows"]],isolation=p["environment"],data_origin="SYNTHETIC")))

if __name__=="__main__":
    print(verify())
