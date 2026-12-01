"""Paired template-cluster intervals for the product and the lexical baseline."""
from collections import defaultdict
import json
from pathlib import Path
import random
import sys


def report(raw, output):
    groups=defaultdict(list)
    for line in raw.read_bytes().splitlines():
        row=json.loads(line)
        for family in ("all",row["family"]):
            groups[row["panel"],row["scale"],family].append(row)
    rng=random.Random(1106)
    summaries=[]
    for (panel,scale,family),rows in sorted(groups.items()):
        clusters=defaultdict(list)
        for r in rows:
            clusters[r["cluster"]].append(int(r["observed"]==r["expected"])-int(r["lexical_rank"]==r["expected"]))
        units=[(sum(values),len(values)) for values in clusters.values()]
        estimates=[]
        for _ in range(2000):
            sample=rng.choices(units,k=len(units))
            estimates.append(sum(n for n,_ in sample)/sum(d for _,d in sample))
        estimates.sort()
        positives=[r for r in rows if r["expected"]]
        recall=sum(len(set(r["expected"])&set(r["observed"][:10]))/len(r["expected"]) for r in positives)
        summaries.append(dict(panel=panel,scale=scale,family=family,queries=len(rows),clusters=len(clusters),
                              positive=len(positives),recall_at_10=recall/len(positives) if positives else None,
                              false_returns=sum(bool(r["observed"]) for r in rows if not r["expected"]),
                              matched_accuracy_difference=sum(sum(v) for v in clusters.values())/len(rows),
                              paired_95=[estimates[49],estimates[1949]]))
    output.write_text(json.dumps(summaries,indent=2),encoding="utf8")
    print(len(summaries))


if __name__=="__main__":
    report(*(Path(v).resolve() for v in sys.argv[1:]))
