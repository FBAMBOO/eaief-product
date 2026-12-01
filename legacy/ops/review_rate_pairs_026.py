"""Recalculate the matched 126-key numeric panel from receiver payloads and ordinary product reads."""
from collections import Counter,defaultdict
from contextlib import closing
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
OLD=BASE/"evaluation/decision-matrix-fixed-024"
TASKS=("T01","T-AC-01","T-AC-09")
OUT=BASE/"remediation-026/review"
PERIODS=["2026-10","2026-11"]


def read(p):return json.loads(p.read_bytes())


def encode(value):return json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()


def pin(p):return dict(path=p.relative_to(ROOT).as_posix(),sha256=sha256(p.read_bytes()).hexdigest())


def freeze(p,value):
    if p.exists():
        assert read(p)==value
    else:
        with p.open("xb") as f:f.write(encode(value))


def matrix(folder):
    result={}
    for p in sorted(folder.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s,raw,h in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells"):
                if t not in TASKS:continue
                k=t,a,s;assert sha256(raw).hexdigest()==h and k not in result
                r=json.loads(raw);b=r["receipt"]["body"];response=r["delivery"]["response"]
                body=json.dumps(b,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
                assert sha256(body).hexdigest()==r["receipt"]["sha256"]==r["delivery"]["body_sha256"]
                assert b["seed"]==s and b["n_predict"]==2 and response["tokens_predicted"]<=2 and len(b["prompt"])+2<=1024
                assert not response["truncated"] and response["content"].strip() in list("ABC")
                result[k]=(r,dict(path=p.relative_to(ROOT).as_posix(),raw_sha256=h))
    return result


def rates(rows):
    grouped={}
    for p,g,u,h,_ in rows:
        assert p in PERIODS and (p,g) not in grouped and h>0
        grouped[p,g]=(Fraction(str(u)),Fraction(str(h)))
    groups={g for p,g in grouped if p==PERIODS[0]}
    assert groups and groups=={g for p,g in grouped if p==PERIODS[1]}
    weights=[];weighted=[]
    for period in PERIODS:
        h=sum(grouped[(period,g)][1] for g in groups)
        weights.append({g:grouped[(period,g)][1]/h for g in groups})
        weighted.append(sum(grouped[(period,g)][0] for g in groups)/h)
    within=sum(weights[1][g]*(grouped[PERIODS[1],g][0]/grouped[PERIODS[1],g][1]
                    -grouped[PERIODS[0],g][0]/grouped[PERIODS[0],g][1]) for g in groups)
    baseline,current=weighted;delta=current-baseline
    return dict(baseline=baseline,current=current,within=within,mix=delta-within,delta=delta,
                relative_change=delta/baseline if baseline else None)


def operation(version,k,h,option,rule,truth,ontology):
    p=BASE/f"remediation-{version}/quality/business"/k[0]/(h+".json")
    r=read(p)
    assert (r["task"],r["variant"],r["seed"])==k and r["model_pin"]==h and r["selected"]==option
    if r["returncode"]:
        assert not r["control"] and not r["joint"]
        return dict(control=False,joint=False,raw=pin(p),errors=[r["returncode"]]),None
    product=r["actual"];query=product["query"]
    q=rates(query["rows"]);a=product["analysis"]
    confirmed=(product["state"]=="ok" and bool(product["metric_roots"]) and
               query["rows"]==query["independent_keyed"]==truth["source_keyed"] and a==truth["positive"]["analysis"])
    assert [Fraction(x) for x in a["rates"]]==[q["baseline"],q["current"]]
    assert Fraction(a["within"])==q["within"] and Fraction(a["mix"])==q["mix"]
    facts=dict(before=float(q["baseline"]),after=float(q["current"]),within=float(q["within"]),mix=float(q["mix"]),
               relative=round(float(q["relative_change"]),4),causal=a["causal"],ontology=bool(ontology),
               matched=query["parameters"]==dict(m1=PERIODS[0],m2=PERIODS[1],cutoff=20),
               reconciled=query["rows"]==query["independent_keyed"]==truth["source_keyed"])
    bad=[name for name,value in rule["fixed_meanings"][option].items() if facts[name]!=value]
    assert facts==r["facts"] and set(bad)==set(r["mismatches"])
    assert (confirmed,confirmed and not bad)==(r["control"],r["joint"])
    return dict(control=confirmed,joint=confirmed and not bad,proposal_conflicts=sorted(bad),raw=pin(p)),q


def grade(rows,field):
    before=sum(row["025"][field] for row in rows);after=sum(row["026"][field] for row in rows)
    gained=sum(not row["025"][field] and row["026"][field] for row in rows)
    lost=sum(row["025"][field] and not row["026"][field] for row in rows)
    return dict(eligible=len(rows),before=before,after=after,gained=gained,lost=lost,
                net_change=(after-before)/len(rows),observed_loss=lost/len(rows))


def summary(rows):
    return {field:grade(rows,field) for field in ("correct","joint","control")}


def run():
    matrices={v:matrix(OLD if v=="024" else BASE/f"remediation-{v}/quality/fixed") for v in ("024","025","026")}
    expected=set(matrices["024"]);assert len(expected)==126 and all(set(r)==expected for r in matrices.values())
    prior=BASE/"evaluation/numeric-advice-024/recovery-003/protocol.json";rule=read(prior)["rule"]
    truth=read(ROOT/rule["standard"]["path"])["observed"]
    ontology=read(ROOT/rule["ontology"]["path"])["observed"]["ontology_access"]
    key=BASE/"evaluation/decision-matrix/fixed-answers.json";gold=read(key)
    rows=[]
    for k in sorted(expected):
        t,a,s=k;old,oldh=matrices["024"][k];answer=gold[t][str(s)]
        allowed="validation:typed-packet" in old["operations"]
        observed=dict(task=t,variant=a,seed=s,validation_enabled=allowed,original=oldh,original_correct_letter=answer)
        for version in ("025","026"):
            r,locator=matrices[version][k];native=r["delivery"]["response"]
            assert r["parent_raw_sha256"]==oldh["raw_sha256"] and r["options"]==old["options"]
            assert r["evidence"]==old["evidence"] and r["source_pins"]==old["source_pins"] and r["operations"]==old["operations"]
            letter=native["content"].strip();option=r["options"]["ABC".index(letter)]
            outcome,q=operation(version,k,locator["raw_sha256"],option,rule,truth,ontology)
            marker="Registered group-rate calculation: "
            native_projection=[json.loads(line[len(marker):]) for line in native["prompt"].splitlines() if line.startswith(marker)]
            authored_projection=[json.loads(line[len(marker):]) for line in r["prompt"].splitlines() if line.startswith(marker)]
            assert native_projection==authored_projection and len(native_projection)==int(version=="026" and allowed)
            observed[version]=dict(letter=letter,correct=letter==answer,model=locator,selected=option,**outcome)
            if version=="026":
                state=native_projection[0]["status"] if native_projection else "not_enabled"
                observed["projection"]=state;observed["numeric_facts"]=None
                if state=="verified":
                    doc=native_projection[0]
                    assert q and all((Fraction(doc[k]) if doc[k] is not None else None)==v for k,v in q.items())
                    observed["numeric_facts"]={k:doc[k] for k in q}
                    observed["authorized_document_refs"]=[dict(source=x["source_ref"],evidence=x["evidence_ref"],snapshot=x["source_snapshot"]) for x in r["evidence"]]
                if not allowed:
                    previous=matrices["025"][k][0]
                    assert r["prompt"]==previous["prompt"] and r["receipt"]["body"]==previous["receipt"]["body"]
        rows.append(observed)
    target=OUT/"rate-pairs.jsonl.gz"
    artifact=gzip.compress(b"".join(encode(row)+b"\n" for row in rows),mtime=0)
    if target.exists():assert target.read_bytes()==artifact
    else:
        with target.open("xb") as f:f.write(artifact)
    groups=defaultdict(list)
    for row in rows:
        groups[(row["task"],row["validation_enabled"],row["projection"])].append(row)
    bytask={t:summary([r for r in rows if r["task"]==t]) for t in TASKS}
    ci={}
    for key_field in ("correct","joint","control"):
        deltas=[v[key_field]["net_change"] for v in bytask.values()]
        rng=Random(9246)
        boot=sorted(sum(rng.choices(deltas,k=3))/3 for _ in range(10000))
        ci[key_field]=dict(lower_95=boot[249],upper_95=boot[9749],worst_task_delta=min(deltas),
                           lower_at_least_minus_five_points=boot[249]>=-0.05,lower_strictly_positive=boot[249]>0)
    counts=Counter(r["projection"] for r in rows)
    result=dict(recalculator=pin(Path(__file__).resolve()),command="python -I -B -X utf8 ops/review_rate_pairs_026.py",
        registrations={v:pin(BASE/f"remediation-{v}/quality/fixed/protocol.json") for v in ("025","026")},
        business_protocols={v:pin(BASE/f"remediation-{v}/quality/business/numeric-registration.json") for v in ("025","026")},
        original=pin(prior),original_answers=pin(key),
        original_dataset=pin(ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"),
        source_standard=rule["standard"],ontology_standard=rule["ontology"],
        model_databases={v:[pin(p) for p in sorted(folder.glob("worker-*.sqlite"))] for v,folder in
                         (("024",OLD),("025",BASE/"remediation-025/quality/fixed"),("026",BASE/"remediation-026/quality/fixed"))},
        rows=pin(target),totals=summary(rows),by_task=bytask,
        by_task_validation_result=[dict(task=t,validation_enabled=allow,projection=scope,**summary(v)) for (t,allow,scope),v in sorted(groups.items())],
        by_variant={a:summary([r for r in rows if r["variant"]==a]) for a in sorted({r["variant"] for r in rows})},
        source_fact_delivery=dict(states=counts,exact_facts=6*counts["verified"],verified_rows=counts["verified"],
            rule="Six source-derived fractions are extracted from the native model's decoded prompt and matched to a fresh native query and independently evaluated group weights. Counts cover repeated deliveries of the original synthetic two-period fixture. The proposal is graded separately."),
        task_cluster_interval=ci,interval_scope="025/026 model-choice, native business and guard changes on 3 repeated numeric tasks. Resample paired task differences 10,000 times with seed 9246; descriptive transfer of the existing -5 percentage-point margin, not the broader 24-task superiority gate.")
    report=OUT/"rate-pairs.json"
    freeze(report,result)
    print(json.dumps(dict(report=pin(report),totals=result["totals"],projection=counts,ci=ci),ensure_ascii=False))


if __name__=="__main__":run()
