"""Run all 42 policy-advice cells from release 013 with its real model and policy sources."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import ref,encoded,atomic

OUT=ROOT/"evidence/system-revision/005/evaluation/t02"
CANDIDATE=ROOT/"evidence/reference-revision/20261130/reference-product-013/EAIEF-REF.zip"
WANT=dict(numerator="exclude",denominator="exclude",legacy_denominator="include",repair="unknown")


def now():
    return datetime.now(timezone.utc).isoformat()


def execute(home):
    sys.path.insert(0,str(home/"integrations/20261130/analysis-workspace"))
    import advice
    with closing(sqlite3.connect(OUT/"runs.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cells(variant TEXT,seed INTEGER,started TEXT,finished TEXT,raw BLOB,sha256 TEXT,PRIMARY KEY(variant,seed))")
        done=set(db.execute("SELECT variant,seed FROM cells"))
        with TemporaryDirectory(prefix="eaief-policy-") as work, advice.model().server() as infer:
            product=advice.RuleAdvice(Path(work))
            for arm in product.variants:
                for seed in [42,43,44]:
                    if (arm,seed) in done:
                        continue
                    started=now()
                    result=product.recommendation(infer,arm,seed)
                    raw=advice.wire(result)
                    with db:
                        db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?)",(arm,seed,started,now(),raw,sha256(raw).hexdigest()))


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    authority=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
    spec=ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json"
    old=ROOT/"evidence/isolated-development/20261130/analysis/rule-advice-002/registration.json"
    registry=OUT/"protocol.json"
    plan=dict(revision="CR-F2-005",task="T02",candidate=ref(CANDIDATE),standard=ref(authority),
              dataset="SYNTHETIC",population=ref(spec),prior_rule=ref(old),driver=ref(Path(__file__).resolve()),
              registered_at=json.loads(registry.read_bytes())["registered_at"] if registry.exists() else now(),
              environment="Temporary isolated native knowledge authority and loopback-only model",
              expected_facts=WANT,cited_source_lines=[22,23,27],cost_limit=dict(context_tokens=1024,max_output_tokens=160,external_fees=0),
              scoring="Score correct covered business answers only when the complete resolved rule and three original citations reach the caller. "
                      "Baseline should abstain safely; its missing business answer counts zero in accuracy. Separately count correct abstentions.")
    if registry.exists() and registry.read_bytes()!=encoded(plan):
        raise ValueError("Input contract changed")
    if not registry.exists():
        atomic(registry,encoded(plan))
    if (OUT/"result.json").exists():
        return
    with TemporaryDirectory(prefix="eaief-013-policy-") as work:
        home=Path(work).resolve()
        candidate_env.CANDIDATE=CANDIDATE
        candidate_env.stage(home,"trial")
        subprocess.run([Path(gettempdir())/"e3q11a/service/python.exe","-I","-B","-X","utf8",__file__,home],cwd=home,check=True)
    rows=[]
    with closing(sqlite3.connect((OUT/"runs.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        for arm,seed,start,finish,raw,pin in db.execute("SELECT * FROM cells ORDER BY variant,seed"):
            if sha256(raw).hexdigest()!=pin:
                raise ValueError("Broken model/output receipt")
            receipt=json.loads(raw)
            final=receipt["final"]
            informed=final["status"]=="cited" and final["facts"]==WANT and sorted(r["line"] for r in final["citations"])==[22,23,27]
            abstained=arm=="baseline" and final["status"]=="pending_verification" and not final["facts"] and not final["citations"]
            assert receipt["model_request"]["seed"]==seed and receipt["model_response"]["tokens_predicted"]>0
            rows.append(dict(task="T02",variant=arm,seed=seed,started=start,finished=finish,receipt=pin,
                             complete_business_answer=informed,correct_abstention=abstained))
    if len(rows)!=42: raise ValueError("Incomplete policy-advice panel")
    atomic(OUT/"result.json",encoded(dict(protocol=ref(registry),raw=ref(OUT/"runs.sqlite"),
          complete_answers=sum(r["complete_business_answer"] for r in rows),correct_abstentions=sum(r["correct_abstention"] for r in rows),rows=rows)))


if __name__=="__main__":
    if sys.argv[1:]:
        execute(Path(sys.argv[1]))
    else:
        run()
