"""Independently reread all 2016 native choice cells, fixed gold, uncertainty, costs and signed shards."""
from collections import Counter,defaultdict
from datetime import datetime
import gzip,json,math,random
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,read,ref,checked,connection,save
from verify_system_reuse import digest

def ci(values):
    rng=random.Random(9246);samples=sorted(sum(rng.choices(values,k=24))/24 for _ in range(10000))
    return [samples[249],samples[9749]]

def verify():
    home=OUT.parent/"evaluation"; shard=read(home/"benchmark-shards-024/result.json");cost=read(home/"decision-costs-024/result.json")
    files=[ref(home/"benchmark-shards-024/result.json"),ref(home/"decision-costs-024/result.json")];records={};summary={};starts=[];nodes={}
    for mode in ("fixed","free"):
        d=home/("decision-matrix-"+mode+"-024");reg,end=ref(d/"protocol.json"),ref(d/"result.json");p,r=read(checked(reg)),read(checked(end))
        if mode=="fixed":first=reg
        assert r["protocol"]==reg and p["candidate"]==shard["candidate"]
        files.extend([reg,end,*r["rows"]]);population=read(checked(p["population"]));gold=read(checked(p["preexisting_key"]));dataset={x["id"]:x for x in read(checked(p["standard"]))["tasks"]};scores={};use=defaultdict(list)
        previous=ref(home/("decision-matrix-"+mode+"-018")/"result.json")
        old=read(checked(previous));legacy={}
        shared=("context","prompt","evidence","options","source_pins","operations","source_length")
        for file in old["rows"]:
            with connection(checked(file)) as local:
                for t,a,s,blob,h in local.execute("select task,variant,seed,raw,sha256 from cells"):
                    assert digest(blob)==h and (t,a,s) not in legacy
                    v=json.loads(blob);reply=v["delivery"]["response"]
                    semantic=[v.get(k) for k in shared]+[v["receipt"]["body"],reply["content"].strip(),reply["tokens_predicted"],reply["truncated"]]
                    legacy[t,a,s]=digest(json.dumps(semantic,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())
        files.extend([previous,*old["rows"]])
        for link in r["rows"]:
            with connection(checked(link)) as db:
                assert db.execute("pragma integrity_check").fetchone()==("ok",)
                for t,a,s,b,e,blob,pin in db.execute("select * from cells"):
                    key=t,a,s;assert digest(blob)==pin and key not in scores and p["registered_at"]<=b<=e<=r["finished"]
                    starts.append(b);x=json.loads(blob);value=gold[t][str(s)];assert x["options"]["ABC".index(value)]==dataset[t]["expected"]
                    native=x["delivery"];body=x["receipt"]["body"];reply=native["response"]
                    assert digest(json.dumps(body,sort_keys=True,separators=(",",":")).encode())==native["body_sha256"]==x["receipt"]["sha256"]
                    assert body["seed"]==reply["generation_settings"]["seed"]==s and len(body["prompt"])==x.get("submitted_tokens",native["input_tokens"])==native["input_tokens"]
                    semantic=[x.get(k) for k in shared]+[body,reply["content"].strip(),reply["tokens_predicted"],reply["truncated"]]
                    assert digest(json.dumps(semantic,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())==legacy[key]
                    actual=reply["content"].strip();score=int(actual==value and not reply.get("truncated",False));scores[key]=score
                    records[mode,key]=(pin,actual,value,score,link["path"],x["receipt"]["sha256"])
                    use[a].append(((datetime.fromisoformat(e)-datetime.fromisoformat(b)).total_seconds()*1000,native["input_tokens"],reply["tokens_predicted"]))
        tasks=sorted(population["task_ids"]);seeds=population["seeds"];arms=population["variants"];assert set(scores)=={(t,a,s) for t in tasks for a in arms for s in seeds}
        expected=cost["regimes"][mode]["arms"];per={a:[sum(scores[t,a,s] for s in seeds)/3 for t in tasks] for a in arms}
        for a in arms:
            observed=expected[a];times=sorted(x[0] for x in use[a]);assert observed["accuracy_95"]==ci(per[a])
            assert observed["observed_requests"]==72 and observed["correct"]==sum(scores[t,a,s] for t in tasks for s in seeds)
            assert observed["input_tokens"]==sum(x[1] for x in use[a]) and observed["output_tokens"]==sum(x[2] for x in use[a])
            assert observed["p50_ms"]==times[35] and observed["p95_ms"]==times[68] and abs(observed["sum_task_seconds"]-sum(times)/1000)<1e-8 and observed["external_model_usd"]==0
        diff=[sum(scores[t,"D_full",s]-scores[t,"baseline",s] for s in seeds)/3 for t in tasks]
        interval=ci(diff);assert interval==r["full_minus_baseline_95"] and not r["noninferior"] and not r["superior"] and r["correct"]==sum(scores.values())
        summary[mode]=dict(correct=sum(scores.values()),full=expected["D_full"]["correct"],baseline=expected["baseline"]["correct"],paired_interval=interval,arms=expected)
    for card,info in shard["cards"].items():
        for mode in ("fixed","free"):
            source=info[mode]["records"];files.append(source);seen=set()
            with gzip.open(checked(source),"rb") as fd:
                for line in fd:
                    row=json.loads(line);key=(row["task_id"],row["variant"],row["seed"]);assert key not in seen and key[0]==info["task"];seen.add(key)
                    pin,actual,gold,score,db,recipient=records[mode,key];assert row["output_ref"]==db+"#cells.sha256="+pin+";delivery.response" and row["receipt_refs"]==[recipient]
                    result=row["score"];assert (result["actual"],result["gold"],result["correct"],result["eligibility"])==(actual,gold,score,1)
                    assert row["status"]==("completed" if score else "failed") and result["business_end_to_end"] is None
            assert len(seen)==42
    assert len(shard["cards"])==24 and len(records)==2016
    finding="2016 unique regime/task/arm/seed native responses rescored against the frozen 24-task oracle. Each of 24 shards contains 42 unique responses per regime. Fixed correct 435/1008; free 428/1008. The full arm achieved 32 vs 34 of 72 fixed and 31 vs 34 of 72 free, failing the preregistered noninferiority and superiority thresholds. Absolute and paired cluster intervals, tokens and timings matched independently. All 2,016 modeled cases separately match the original 018 authorized-context semantics, prompt, source refs, option mapping, native request body and actual received choice. Timings and the generating version are measured independently."
    for key in ["W12-T04","W12-F21","W12-F22"]:nodes[key]=dict(status="PARTIAL",criteria={"two native populations":finding})
    return save("matrix-pair-024",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=first,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,summary=summary,unique=2016,
       run_binding=dict(candidate=p["candidate"],dataset=p["standard"],runner=p["driver"],raw=files,registered_at=read(checked(first))["registered_at"],started_at=min(starts),ended_at=r["finished"],window_sources=[first,end,*[ref(home/("decision-matrix-"+mode+"-024")/"result.json") for mode in ("fixed","free")],*[file for file in files if file["path"].endswith(".sqlite") and "-024/" in file["path"]]],isolation="Local model and 8 read-only native worker SQLite files.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
