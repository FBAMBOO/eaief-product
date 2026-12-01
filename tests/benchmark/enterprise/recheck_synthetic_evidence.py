"""Independent read-only reviewer of native receiver bodies, grouped scores and source lifecycle observations."""
from base64 import b64decode
from collections import Counter
from hashlib import sha256
from pathlib import Path
import gzip
import json
import random
import sys

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/"evidence/W12-H01"
AC=ROOT/"evidence/synthetic-acceptance/20261130"

def sha(raw):
    return sha256(raw).hexdigest()

def read(path):
    return json.loads(path.read_bytes())

def gz(path):
    with gzip.open(path,"rb") as fp:
        return [json.loads(b) for b in fp]

def review(folder,origin):
    measure=read(folder/"measurement.json")
    score=read(folder/"score.json")
    labels=read(origin/"opened-labels.json")
    assert sha((origin/"opened-labels.json").read_bytes())==score["gold_sha256"]
    prereg=read(origin/"commitment.json")
    assert prereg["files"]["labels"]["sha256"]==score["gold_sha256"]
    for f in ("predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz"):
        assert sha((folder/f).read_bytes())==measure["artifacts"][f]
    predictions=gz(folder/"predictions.jsonl.gz")
    received=gz(folder/"receiver.jsonl.gz")
    denied=gz(folder/"denials.jsonl.gz")
    observations={(r["case"],r["arm"]):r for r in predictions}
    receipts={(r["case"],r["arm"]):r for r in received}
    assert set(receipts)==set(observations)=={(k,a) for k in labels for a in ("full","reference","lexical")}
    assert len(observations)==len(predictions)==len(received)==144
    assert len(denied)==24 and all(r["refused"] and r["sends"]==0 for r in denied)
    for key,r in observations.items():
        wire=b64decode(receipts[key]["body_b64"],validate=True)
        assert sha(wire)==r["body_sha256"]==receipts[key]["sha256"]
    result={}
    for arm in ("full","reference","lexical"):
        panel=[r for r in predictions if r["arm"]==arm]
        groups=sorted({r["family"] for r in panel})
        assert len(groups)==6
        diffs=[]
        for family in groups:
            ins=[r for r in panel if r["family"]==family]
            assert len(ins)==8
            diffs.append(sum(int(r["answer"]==labels[r["case"]])-int(observations[r["case"],"full"]["answer"]==labels[r["case"]]) for r in ins)/8)
        rng=random.Random(prereg["criteria"]["bootstrap_seed"])
        samples=sorted(sum(rng.choices(diffs,k=len(groups)))/len(groups) for _ in range(10000))
        interval=[samples[249],samples[9749]]
        correct=sum(r["answer"]==labels[r["case"]] for r in panel)
        tokens=sum(r["input_tokens"] for r in panel)
        base=sum(r["input_tokens"] for r in predictions if r["arm"]=="full")
        official=score["metrics"][arm]
        assert (correct,tokens,interval)==(official["correct"],official["input_tokens"],official["paired_95"])
        assert abs(1-tokens/base-official["input_reduction"])<1e-12
        result[arm]=dict(correct=correct,denominator=48,tokens=tokens,paired_95=interval,saving=1-tokens/base)
    return dict(folder=folder.name,original_labels=origin.name,measurements=len(received),no_delivery=len(denied),result=result,
                registered_before_label_release=folder==origin)

def run(output):
    a=BASE/"synthetic-20261130-001"
    b=BASE/"synthetic-20261130-002"
    panels=[review(a,a),review(b,b),review(BASE/"regression-20261130-001",a)]
    controls=[]
    for rel in ("conditional-004","steward-001","knowledge-005","source-http-003"):
        raw=read(AC/rel/"checks.json")
        assert raw and all(r["passed"] and r["expected"]==r["actual"] for r in raw)
        controls.append(dict(directory=rel,tests=len(raw),sha256=sha((AC/rel/"checks.json").read_bytes())))
    race=read(AC/"conditional-004/native.json")["process_budget_race"]
    dual=read(BASE/"dual-rating-20261130-001/checks.json")
    assert dual["checks"] and all(v is True for v in dual["checks"].values())
    result=dict(reviewer="development root, independent of H01/gate/knowledge implementer",panels=panels,
                controls=controls,native_reservation=race,dual_rating_technical_controls=len(dual["checks"]),enterprise_ratings_observed=0)
    with output.open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print([(p["folder"],p["result"]["reference"]["correct"]) for p in panels],[(c["directory"],c["tests"]) for c in controls])

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
