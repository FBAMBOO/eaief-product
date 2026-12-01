"""Match both budget conditions cell by cell and rescore only the observed choices."""
from collections import Counter,defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref,save

def cells(links):
    for file in links:
        with closing(sqlite3.connect(checked(file).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            for t,a,s,b,e,blob,pin in db.execute("select * from cells"):
                assert digest(blob)==pin
                yield (t,a,s),b,e,json.loads(blob)

def verify():
    folder=OUT.parent/"evaluation/decision-matrix-free"
    start,stop=map(ref,[folder/"protocol.json",folder/"result.json"])
    p,r=read(checked(start)),read(checked(stop))
    assert r["protocol"]==start
    fp=read(checked(p["fixed_design"]));fixed=ref(folder.parent/"decision-matrix/result.json")
    fr=read(checked(fixed)); assert fr["protocol"]==p["fixed_design"] and p["candidate"]==fp["candidate"]
    fixedrows={k:d for k,b,e,d in cells(fr["rows"])}
    dataset={t["id"]:t for t in read(checked(fp["standard"]))["tasks"]}
    oracle=read(checked(p["oracle"])); pop=read(checked(fp["population"]))
    seen=set();counts=defaultdict(Counter); shard=Counter();beg=[]; changed=Counter();long_sources=0
    for key,b,e,d in cells(r["rows"]):
        assert p["registered_at"]<=b<=e<=r["finished"] and key not in seen
        seen.add(key);beg.append(b);t,a,s=key;f=fixedrows[key]
        assert all(f[k]==d[k] for k in ("context","options","source_pins","operations"))
        assert d["options"].count(dataset[t]["expected"])==1
        expected="ABC"[d["options"].index(dataset[t]["expected"])]
        assert oracle[t][str(s)]==expected
        assert len(d["evidence"])==len(f["evidence"])==1
        entire=d["evidence"][0]["text"]; clipped=f["evidence"][0]["text"]
        assert (entire==clipped) or entire[:640]==clipped
        if len(entire)>640:long_sources+=1
        delivery=d["delivery"];stats=counts[a]
        stats["total"]+=1;stats["over_limit"]+=int(delivery is None)
        if delivery is None:
            assert d["status"]=="over_limit" and d["receipt"] is None and d["submitted_tokens"]+2>1024
            score=False
        else:
            body=d["receipt"]["body"];observed=delivery["response"]
            assert digest(json.dumps(body,sort_keys=True,separators=(",",":")).encode())==delivery["body_sha256"]==d["receipt"]["sha256"]
            assert len(body["prompt"])==d["submitted_tokens"]==delivery["input_tokens"] and len(body["prompt"])+2<=1024
            assert body["seed"]==observed["generation_settings"]["seed"]==s and body["n_predict"]==2
            assert d["status"]=="measured"
            score=observed["content"].strip()==expected and not observed.get("truncated",False)
            stats["input_tokens"]+=delivery["input_tokens"];stats["output_tokens"]+=observed["tokens_predicted"]
        stats["correct"]+=score;shard[t]+=score
        fixed_score=f["delivery"]["response"]["content"].strip()==expected
        changed["fixed_only" if fixed_score and not score else "free_only" if score and not fixed_score else "both_correct" if score else "both_incorrect"]+=1
    assert seen==fixedrows.keys()=={(t,a,s) for t in dataset for a in pop["variants"] for s in pop["seeds"]}
    assert len(seen)==r["measurements"]==1008 and counts==r["stats"]
    detail={"population":"Independent matched readback of 1008 natural-length and 1008 fixed-length cells on the same 24 tasks, 14 variants, 3 seeds.",
            "comparison":f"Natural full {counts['D_full']['correct']}/72, baseline {counts['baseline']['correct']}/72; fixed full {fr['correct']['D_full']}/72 and baseline {fr['correct']['baseline']}/72. {long_sources} natural cells exceeded the fixed source-length boundary.",
            "limits":"All 1008 inputs had native replies within the same hard context cap. A choice-only comparison and machine costs do not measure each end-to-end business effect or empirical external prices."}
    return save("free-budget",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=start,execution=stop,recalculator=ref(Path(__file__).resolve()),nodes={k:dict(status="PARTIAL",criteria=detail) for k in ("W12-T04","W12-F21","W12-F22")},
        natural_by_arm=dict(counts),natural_by_task=dict(shard),paired_changes=dict(changed),exceed_640=long_sources,additional_end_to_end_keys=0,
        run_binding=dict(candidate=p["candidate"],dataset=fp["standard"],runner=p["driver"],raw=[fixed,*r["rows"],*fr["rows"],p["oracle"]],
             registered_at=p["registered_at"],started_at=min(beg),ended_at=r["finished"],window_sources=[start,stop,*r["rows"]],isolation=fp["environment"],data_origin="SYNTHETIC")))

if __name__=="__main__":
    print(verify())
