"""Read committed native observations without running any business or security operation."""
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
import json
from math import comb
from pathlib import Path
from random import Random
from statistics import mean, median
import sqlite3
from zipfile import ZipFile

from matrix import ROOT, ARCHIVE, OUT, INPUTS, now, write


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def src(path):
    return dict(path=path.relative_to(ROOT).as_posix(), sha256=digest(path))


def latency_contrasts():
    db = ARCHIVE / "matrix-concise/observations.sqlite"
    reg = load(ARCHIVE / "matrix-concise/registration.json")
    tasks = reg["tasks"]
    data = defaultdict(list)
    tokens = [0, 0, 0]
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1", uri=True)) as conn:
        for task, arm, seed, request, response, raw in conn.execute("SELECT task,variant,seed,request,response,observation FROM cells"):
            val = json.loads(raw)
            assert [sha256(a).hexdigest() for a in (request,response)] == [val["request_sha256"],val["response_sha256"]]
            assert json.loads(request)["seed"] == seed
            usage=val["usage"]
            for j,name in enumerate(("prompt_n","predicted_n","cache_n")):
                tokens[j]+=usage[name]
            data[arm,task].append(val["ms"])
    assert len(data)==336 and all(len(a)==3 for a in data.values())
    results=[]
    for arm in reg["variants"]:
        if arm=="baseline":
            continue
        diffs=[mean(data[arm,t])-mean(data["baseline",t]) for t in tasks]
        rng=Random(20261130)
        estimates=sorted(mean(rng.choices(diffs,k=len(diffs))) for _ in range(10000))
        n=sum(v!=0 for v in diffs)
        lo=min(sum(v>0 for v in diffs),sum(v<0 for v in diffs))
        prob=min(1,2*sum(comb(n,j) for j in range(lo+1))/2**n)
        results.append(dict(arm=arm, tasks=len(diffs), effect_ms=mean(diffs), paired_cluster_percentile_95_ms=[estimates[249],estimates[9749]],
                            sign_test_two_sided=prob, differences_ms=dict(zip(tasks,diffs))))
    holm=0
    for rank,row in enumerate(sorted(results,key=lambda r:r["sign_test_two_sided"])):
        holm=max(holm,min(1,(len(results)-rank)*row["sign_test_two_sided"]))
        row["holm_adjusted_p"]=holm
    return dict(metric="local advisory inference wall-clock milliseconds", raw=src(db), compared_to="baseline", seed=20261130,
                clusters=24, repeats_per_task_arm=3, intervals="10000 paired task-cluster bootstrap resamples; descriptive, unadjusted 95% percentiles",
                tests="exact paired task-cluster sign test on per-task mean latency differences; Holm controls 13 comparisons",
                comparisons=results, pooled_latency_ms=dict(p50=median(v for g in data.values() for v in g),p95=sorted(v for g in data.values() for v in g)[957]),
                usage=dict(zip(("prompt","generated","cache"),tokens)), business_effect=None, actual_cost_rate=None)


def historical():
    matrix=load(ARCHIVE/"ledger.json")
    old=load(ROOT/"evidence/synthetic-acceptance/20261130/ac-matrix-003.json")
    cases=[]
    for row in old["rows"]:
        refs = row["sources"] + ([row["dedicated_case"]] if row.get("dedicated_case") else [])
        for ref in refs:
            assert digest(ROOT/ref["path"])==ref["sha256"]
        cases.append(dict(id=row["id"],ac=row["ac"],assertions=row["frozen_assertions"],original_class=row["status"],sources=refs,
                          qualified_specialist_record_needed=row["id"] in {"T-AC02-N","T-AC11-P","T-AC11-N"}))
    scenes=[]
    for n in range(1,7):
        name=f"W12-T{n+4:02}"
        card=next(x for x in matrix["cards"] if x["card"]==name)
        raw=next((a for a in card["registry_evidence"] if a["role"]=="raw"),None)
        if raw is None:
            path=next((ROOT/"evidence"/name).glob("*004/observations.json"))
            rows=load(path); subject=src(path); member=None
        else:
            path=ROOT/raw["path"]
            assert digest(path)==raw["sha256"]
            with ZipFile(path) as archive:
                member=next(q for q in archive.namelist() if q.endswith("/trace.json") and "independent" not in q)
                rows=json.loads(archive.read(member)); subject=src(path)
        assert [r["step"] for r in rows]==[f"RUN-{j:02}" for j in range(1,22)]
        assert all(any(r.get(k) is not None for k in ("observed","observation","actual","result","evidence")) for r in rows)
        scenes.append(dict(node=name,case=f"CASE-{n:02}",steps=[r["step"] for r in rows],subject=subject,member=member))
    findings=load(OUT/"findings-native.json")
    previous_findings=load(ARCHIVE/"findings/readback.json")
    assert all(findings[k]==previous_findings[k] for k in ("findings","trace","script_sha256"))
    regulations=next((INPUTS/"F11").glob("07_*.md"))
    quality_refs = (
        ("gates","knowledge"),("source","catalog"),("catalog","actions"),("catalog","knowledge"),("trace","gates"),
        ("gates","handoff"),("gates","score"),("actions",),("actions",),("knowledge","catalog"),
        ("source","gates","knowledge"),("actions","handoff"),("knowledge",),("handoff","score"))
    measures=[]
    lines=[l.strip("|").split("|") for l in regulations.read_text(encoding="utf8").splitlines() if l.startswith("| Q")]
    for (name,definition,threshold),groups in zip(lines,quality_refs,strict=True):
        measures.append(dict(id=name.strip().split()[0],name=name.strip(),definition=definition.strip(),hard_limits=threshold.strip(),
                             selected_native_controls=groups, population_score=None))
    return dict(observed_at=now(),subject=src(ARCHIVE/"product-candidate/EAIEF-SIM.zip"), system_cases=cases, scenes=scenes, measures=measures,
                measure_spec=src(regulations), findings_index=src(OUT/"findings-native.json"),
                finding_rows=[dict(id=f["finding"],node=f["card"],severity=f["severity"],checks=len(f["selected_controls"]),archive=f["archive"],
                                   provenance=f["source_card"],member=f["member"],member_sha256=f["member_sha256"],formal_closure=None) for f in findings["findings"]],
                human_holdout=src(ARCHIVE/"holdout-review.json"))


if __name__=="__main__":
    write(OUT/"historical-observations.json",historical())
    write(OUT/"latency-comparisons.json",latency_contrasts())
