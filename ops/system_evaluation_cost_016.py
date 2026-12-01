"""Prospectively register and derive time, local resource use and uncertainty for both budget groups."""
from contextlib import closing
from datetime import datetime
from math import ceil
from pathlib import Path
from random import Random
import json
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as trial
fixed=trial.fixed
OUT=trial.BASE/"decision-costs-016-r2"

def register():
    OUT.mkdir(exist_ok=True);path=OUT/"protocol.json"
    plan=dict(registered_at=fixed.read(path)["registered_at"] if path.exists() else fixed.now(),revision="CR-F2-005",
        candidate=fixed.ref(trial.CANDIDATE),source_protocols=[fixed.ref(trial.folder(m)/"protocol.json") for m in trial.MODES],
        driver=fixed.ref(Path(__file__).resolve()),time="UTC finish minus start for each native evaluation; report p50 (nearest rank), p95 and sum seconds. Concurrent elapsed times are summed work segments, not wall clock or CPU time.",
        counts=["native request receipts","delivery refusals with zero receiver","case failures","input tokens","output tokens","end-to-end milliseconds"],
        accuracy="Absolute 95% percentile interval over 24 original task clusters, preserving 3 seeds within each; 10000 draws, seed 9246, report each budget group/arm separately.",
        pricing="Native model hosted on the isolated host, external model USD 0. Meter tokens, requests and elapsed time directly; local compute price is unpriced.",
        exclusions="Incorrect choices and budget rejections affect accuracy. Product actions and false permission releases must be counted from native workflow side effects, not inferred from a letter.")
    if path.exists():assert fixed.read(path)==plan
    else:fixed.atomic(path,fixed.encoded(plan))
    return path

def run():
    protocol=register();spec=fixed.read(fixed.SPEC)
    gold=fixed.read(fixed.OUT/"fixed-answers.json");rows={}
    for mode in trial.MODES:
        folder=trial.folder(mode);result=fixed.read(folder/"result.json")
        cells={a:[] for a in spec["variants"]}
        for item in result["rows"]:
            path=fixed.ROOT/item["path"];assert fixed.ref(path)==item
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for t,a,s,beg,end,raw in db.execute("select task,variant,seed,started,finished,raw from cells"):
                    v=json.loads(raw);delivery=v["delivery"]
                    ms=(datetime.fromisoformat(end)-datetime.fromisoformat(beg)).total_seconds()*1000
                    score=int(bool(delivery and delivery["response"]["content"].strip()==gold[t][str(s)] and not delivery["response"].get("truncated",False)))
                    cells[a].append((t,s,ms,score,delivery["input_tokens"] if delivery else 0,delivery["response"]["tokens_predicted"] if delivery else 0,int(delivery is not None)))
        by_arm={}
        for arm,obs in cells.items():
            assert len(obs)==72 and len({(r[0],r[1]) for r in obs})==72
            scores=[sum(r[3] for r in obs if r[0]==t)/3 for t in sorted(spec["task_ids"])]
            rng=Random(9246)
            ranks=sorted(sum(rng.choices(scores,k=24))/24 for _ in range(10000))
            times=sorted(r[2] for r in obs);total=sum(r[3] for r in obs)
            assert result["stats"][arm]["correct"]==total
            by_arm[arm]=dict(cells=len(obs),correct=total,incorrect=len(obs)-total,accuracy_95=[ranks[249],ranks[9749]],observed_requests=sum(r[6] for r in obs),
                delivery_refusals=sum(not r[6] for r in obs),input_tokens=sum(r[4] for r in obs),output_tokens=sum(r[5] for r in obs),
                p50_ms=times[ceil(len(obs)*.5)-1],p95_ms=times[ceil(len(obs)*.95)-1],sum_task_seconds=sum(times)/1000,external_model_usd=0)
        rows[mode]=dict(result=fixed.ref(folder/"result.json"),arms=by_arm)
    fixed.atomic(OUT/"result.json",fixed.encoded(dict(protocol=fixed.ref(protocol),regimes=rows)))

if __name__=="__main__":
    if sys.argv[1:]==["register"]:register()
    else:run()
