"""Audit the 013 citation-advice and period-analysis business trials."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import json
from math import isclose
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, checked, read, ref, digest, canonical, save


def fetch(path, sql):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        return db.execute(sql).fetchall()


def citation():
    folder=OUT.parent/"evaluation/t02"
    protocol,execution=ref(folder/"protocol.json"),ref(folder/"result.json")
    p,results=read(checked(protocol)),read(checked(execution))
    assert results["protocol"]==protocol
    source=next((ROOT/".runtime/verified/F11/input_v1").glob("DEL-07_*.md"));text=source.read_text(encoding="utf8").splitlines()
    assert "Exclude training." in text[21] and "count training in denominator" in text[22] and "confirmation v2" in text[26]
    expected={"numerator":"exclude","denominator":"exclude","legacy_denominator":"include","repair":"unknown"}
    assert p["expected_facts"]==expected
    group=read(checked(p["population"]))
    keys={(a,s) for a in group["variants"] for s in group["seeds"]}; emitted={}
    indexes={(r["variant"],r["seed"]):r for r in results["rows"]};times=[]
    for arm,seed,start,end,raw,pin in fetch(checked(results["raw"]),"select * from cells order by variant,seed"):
        record=json.loads(raw);item=record["final"];idx=indexes[arm,seed]
        assert digest(raw)==pin==idx["receipt"] and record["seed"]==record["model_request"]["seed"]==seed
        assert record["variant"]==arm and record["model_response"]["tokens_predicted"]>0 and record["draft_authority"] is False
        assert p["registered_at"]<=start<=end
        times.append((start,end))
        if arm=="baseline":
            assert item["status"]=="pending_verification" and item["facts"] is None and item["citations"]==[]
            emitted[arm,seed]="ABSTAINED"
        else:
            assert item["status"]=="cited" and item["facts"]==expected and sorted(c["line"] for c in item["citations"])==[22,23,27]
            for cite in item["citations"]:
                assert cite["file_sha256"]==ref(source)["sha256"] and cite["key"] in text[cite["line"]-1]
                assert record["retrieval"]["returned"][cite["key"]]=={"content_sha256":cite["sha256"],"revision":cite["revision"]}
            emitted[arm,seed]="EXACT"
    assert set(emitted)==keys and Counter(emitted.values())=={"EXACT":39,"ABSTAINED":3}
    entity=next(row for row in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"] if row["id"]=="W12-B02")
    finding="42/42 unique T02 variant-seed keys contain actual isolated product and model responses, eligible outcomes and original usage. 39 complete exact sourced rule answers and 3 safe abstentions; end-to-end correct business answers 39/42."
    criteria={"acceptance/0":finding}
    status={"status":"PASS","criterion_sha256":canonical(entity),"criteria":criteria,
        "requirements":{"acceptance/0":{"status":"PASS","finding":finding,"evidence":results["raw"]}}}
    return save("business-T02",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=protocol,execution=execution,recalculator=ref(Path(__file__).resolve()),nodes={"W12-B02":status},
        run_binding=dict(candidate=p["candidate"],dataset=ref(source),runner=p["driver"],raw=[results["raw"],ref(source)],registered_at=p["registered_at"],
        started_at=min(x[0] for x in times),ended_at=max(x[1] for x in times),window_sources=[protocol,execution,results["raw"]],isolation=p["environment"],data_origin="SYNTHETIC")))


def period():
    folder=OUT.parent/"evaluation/matrix"
    p=read(folder/"protocol.json");run=read(folder/"execution.json"); assert run["scope"]==ref(folder/"protocol.json")
    gold=p["expectations"];actual=fetch(checked(run["bindings"]),"select task,variant,seed,receipt,actual,drafts from bindings")
    raw={pin:blob for pin,blob in fetch(checked(run["raw"]),"select sha256,body from executions")}
    assert len(raw)==len(actual)==126 and len({r[:3] for r in actual})==126
    for task,arm,seed,pin,machine,drafts in actual:
        assert digest(raw[pin])==pin
        obj=json.loads(raw[pin]);visible=json.loads(machine)
        assert visible["execution_evidence"]["sha256"]==pin and obj["query"]["rows"]==obj["query"]["independent_keyed"]
        assert set(obj["physical_sources"])=={"employee_dim","time_fact","work_fact"} and obj["query"]["parameters"]["cutoff"]==gold["cutoff"]
        bins=defaultdict(list)
        for m,manager,units,hours,rate in obj["query"]["rows"]:
            assert rate==units/hours
            bins[m].append((manager,units,hours))
        values=[];weights=[]
        for m in gold["months"]:
            group=sorted(bins[m]);q=sum(r[2] for r in group)
            values.append([r[1]/r[2] for r in group]);weights.append([r[2]/q for r in group])
        rates=[sum(v*w for v,w in zip(vs,ws)) for vs,ws in zip(values,weights)]
        within=sum((b-a)*w for a,b,w in zip(*values,weights[0]))
        mix=sum((b-a)*v for a,b,v in zip(*weights,values[1]))
        assert rates==visible["analysis"]["rates"]==[gold["baseline_rate"],gold["current_rate"]]
        assert isclose((rates[1]-rates[0])/rates[0],gold["relative_change"]) and within==gold["within"]==visible["analysis"]["within"] and mix==gold["mix"]==visible["analysis"]["mix"]
        assert visible["analysis"]["causal"] is False and set(json.loads(drafts))=={"matrix","matrix-concise"}
    assert Counter(x[0] for x in actual)=={t:42 for t in p["query_tasks"]}
    return save("business-period",dict(registration=ref(folder/"protocol.json"),execution=ref(folder/"execution.json"),recalculator=ref(Path(__file__).resolve()),
        raw=[run["bindings"],run["raw"]],fresh_period_analyses=126,verified_rates=[6,4],within=-1,mix=-1,causal=False,
        scope="Three task shards include fresh pinned native analysis and historical advisory drafts. Separate recomputation is needed for each original compound task criterion."))

if __name__=="__main__":
    print(citation(),period())
