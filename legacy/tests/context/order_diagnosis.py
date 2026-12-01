"""Reconcile strategy orders, native payloads and family outcomes before the next sealed trial."""
from collections import Counter
import gzip
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.context._package import build


def analyze(cases_path,gold_path,predictions):
    cases=json.loads(cases_path.read_bytes())
    gold=json.loads(gold_path.read_bytes())
    if isinstance(gold,list):gold={c["case"]:c["gold"] for c in gold}
    with gzip.open(predictions,"rt",encoding="utf8") as stream:
        observed={(r["case"],r["arm"]):r for r in map(json.loads,stream)}
    rows=[]
    for c in cases:
        k=c["case"]
        b=dict(c["req"],allow=True,destination="SIM-local-model")
        lexical=build(c["snap"],b,c["question"],"lexical")
        raw=build(c["snap"],b,c["question"],"reference")
        roots={r["hash"]:(r["root"],r["text"],r["unit"]) for r in lexical["docs"]}
        lx=[r["hash"] for r in lexical["docs"]]; ref=[r["hash"] for r in raw["docs"]]
        if Counter(lx)!=Counter(ref):raise ValueError("Different qualified atom sets")
        a={arm:observed[k,arm] for arm in ("full","lexical","reference")}
        same=a["lexical"]["body_sha256"]==a["reference"]["body_sha256"]
        if same!=(lx==ref):raise ValueError("Unexplained order versus wire difference")
        rows.append(dict(case=k,family=c["family"],same_native_payload=same,identical_hard_atoms=sorted(lx),
                  lexical_roots=[roots[x][0] for x in lx],reference_roots=[roots[x][0] for x in ref],
                  answers={arm:x["answer"] for arm,x in a.items()},gold=gold[k],
                  actual_bodies={arm:x["body_sha256"] for arm,x in a.items()}))
    return dict(cases=len(rows),identical_wires=sum(r["same_native_payload"] for r in rows),
                answers_differ=sum(r["answers"]["lexical"]!=r["answers"]["reference"] for r in rows),rows=rows)


if __name__=="__main__":
    subject=ROOT/"evidence/W06-T03"
    panels=[("public",subject/"repair-001/public-label-free.json",ROOT/".runtime/verified/E2/context/evidence/fixtures.json")]
    for name,number in (("first-holdout-regression",1),("second-holdout-regression",2),("blind",3)):
        folder=subject/f"independent-core-blind-{number:03}"
        panels.append((name,folder/"released-inputs.json",folder/"revealed-labels.json"))
    result={name:analyze(cases,gold,subject/"attempt-004"/name/"predictions.jsonl.gz") for name,cases,gold in panels}
    with Path(sys.argv[1]).open("x",encoding="utf8") as out:
        json.dump(result,out,indent=2)
        out.write("\n")
