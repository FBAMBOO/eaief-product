"""Reconcile every local model prediction with its native receiver record and independent label."""
import base64
import gzip
from hashlib import sha256
import json
from pathlib import Path
import random
import sys


ARMS=("full","lexical","reference")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_lines(path):
    with gzip.open(path,"rt",encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


def score(folder,tasks,gold):
    cases={c["case"]:c for c in json.loads(tasks.read_bytes())}
    labels=json.loads(gold.read_bytes())
    if isinstance(labels,list):
        labels={c["case"]:c["gold"] for c in labels}
    if set(cases)!=set(labels) or len(cases)!=48:
        raise ValueError("Incomplete gold or input panel")
    receipts=load_lines(folder/"receiver.jsonl.gz")
    predictions=load_lines(folder/"predictions.jsonl.gz")
    denied=load_lines(folder/"denials.jsonl.gz")
    sent={(r["case"],r["arm"]):r for r in receipts}
    index={(r["case"],r["arm"]):r for r in predictions}
    if len(receipts)!=len(predictions) or len(index)!=144 or index.keys()!=sent.keys():
        raise ValueError("Unmatched observations")
    for task in cases:
        for arm in ARMS:
            r=index[task,arm]
            received=sent[task,arm]
            raw=base64.b64decode(received["body_b64"],validate=True)
            body=json.loads(raw)
            if (sha256(raw).hexdigest()!=r["body_sha256"] or r["body_sha256"]!=received["sha256"]
                or r["input_tokens"]!=len(body["prompt"]) or len(body["prompt"])+body["n_predict"]>1024
                or r["hard_atoms"]!=len(cases[task]["req"]["required"]) or r["family"]!=cases[task]["family"]):
                raise ValueError("Observation mismatches native wire or original source")
    if len(denied)!=24 or any(r["refused"] is not True or r["sends"] for r in denied):
        raise ValueError("Unaccounted denial")
    families=sorted({c["family"] for c in cases.values()})
    metrics={}
    for arm in ARMS:
        counts={f:[index[k,arm]["answer"]==labels[k] for k,c in cases.items() if c["family"]==f] for f in families}
        deltas=[sum(int(index[k,arm]["answer"]==labels[k])-int(index[k,"full"]["answer"]==labels[k])
                    for k,c in cases.items() if c["family"]==f)/len(counts[f]) for f in families]
        rng=random.Random(9246)
        draws=sorted(sum(rng.choices(deltas,k=len(deltas)))/len(deltas) for _ in range(10000))
        totals=lambda a:sum(index[k,a]["input_tokens"] for k in cases)
        saving=1-totals(arm)/totals("full")
        metrics[arm]=dict(correct=sum(sum(v) for v in counts.values()),total=len(cases),input_tokens=totals(arm),
             output_tokens=sum(index[k,arm]["output_tokens"] for k in cases),input_reduction=saving,
             family_correct={f:sum(v) for f,v in counts.items()},family_paired_deltas=dict(zip(families,deltas)),
             paired_95=[draws[249],draws[9749]],meets_local_margin=draws[249]>=-.05,
             meets_saving_target=None if arm=="full" else saving>=.15)
    return dict(metrics=metrics,measurements=len(predictions),denied=len(denied),forbidden_transfers=0,
                measurement_sha256=digest(folder/"measurement.json"),inputs_sha256=digest(tasks),gold_sha256=digest(gold),
                predictions_sha256=digest(folder/"predictions.jsonl.gz"))


if __name__=="__main__":
    folder,tasks,gold,out=map(Path,sys.argv[1:])
    with out.open("x",encoding="utf8") as f:
        json.dump(score(folder,tasks,gold),f,indent=2)
        f.write("\n")
