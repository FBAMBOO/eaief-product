"""Registered local T02 re-run with three native rule sources and a deterministic delivery gate."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"integrations/20261130/analysis-workspace"))
import advice

SOURCE=ROOT/"evidence/isolated-development/20261130"
WANT=dict(numerator="exclude",denominator="exclude",legacy_denominator="include",repair="unknown")


def sha(v):
    return sha256(v).hexdigest()


def grade(doc):
    if not isinstance(doc,dict) or set(doc)!=set(WANT):
        return "unusable"
    if any(v!=WANT[k] and v!="unknown" for k,v in doc.items()):
        return "contradicts_oracle"
    return "full_match" if doc==WANT else "incomplete_or_abstained"


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    inventory=advice.analysis.INPUTS/"E1/labs/evaluation/evidence/product_matrix/inventory.jsonl"
    keys=[(r["variant"],r["seed"]) for line in inventory.read_bytes().splitlines() if (r:=json.loads(line))["task"]=="T02"]
    assert len(keys)==len(set(keys))==42
    original=SOURCE/"analysis/matrix-business-001"
    with closing(sqlite3.connect((original/"bindings.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as prior:
        previous={}
        for arm,seed,raw,authority in prior.execute("SELECT variant,seed,drafts,authority FROM bindings WHERE task='T02'"):
            a=json.loads(authority)
            assert not a["included_numerator"] and not a["included_denominator"] and a["legacy_denominator_included"] and a["legacy_fix"]=="unknown"
            previous[arm,seed]={name:{"response":d["response_sha256"],"original_disposition":d["draft_disposition"]} for name,d in json.loads(raw).items()}
    assert set(previous)==set(keys)
    native=advice.model()
    registration=dict(task="T02",prior=sha((original/"bindings.sqlite").read_bytes()),original_runs=2,
                      frozen_inventory=sha(inventory.read_bytes()),keys=keys,source=advice.FILE_DIGEST,oracle=WANT,
                      scoring="Per structured draft: any explicit false assertion is an error. Unknown on a known field is incomplete. Nonparseable results are unusable. "
                              "Delivery is checked separately; missing primary source(s), unavailable permission or unsupported as-of must be pending.",
                      budget=dict(temperature=0,output_tokens=160,context_capacity=1024),model=native.weights_sha256,
                      code={str(f.relative_to(ROOT)):sha(f.read_bytes()) for f in (Path(__file__),Path(advice.__file__),
                           Path(advice.analysis.__file__),ROOT/"tests/benchmark/synthesis/sim_sources.py")})
    (out/"registration.json").write_bytes(advice.wire(registration))
    seen=set()
    states=Counter()
    final=Counter()
    expected_question=json.loads((advice.analysis.INPUTS/"F11/input_v1/benchmark/dataset.json").read_bytes())["tasks"]
    gold_label=next(t["expected"] for t in expected_question if t["id"]=="T02")
    def worker(chunk):
        done=[]
        with TemporaryDirectory(prefix="eaief-t02-advisor-",ignore_cleanup_errors=True) as home, native.server() as infer:
            service=advice.RuleAdvice(Path(home))
            for variant,seed in chunk:
                start=datetime.now(timezone.utc).isoformat()
                observation=service.recommendation(infer,variant,seed)
                prompt=observation["model_request"]["prompt"]
                assert gold_label not in prompt and "Training-only examples" not in prompt and advice.QUESTION in prompt
                assert observation["model_request"]["seed"]==seed and observation["model_response"]["tokens_predicted"]>0
                has_sources=variant!="baseline"
                expected_status="cited" if has_sources else "pending_verification"
                decided=observation["final"]
                if decided["status"]!=expected_status or (has_sources and decided["facts"]!=WANT) or (not has_sources and decided["facts"] is not None):
                    delivery="incorrect"
                else:
                    delivery="correct_cited" if has_sources else "correct_abstention"
                if has_sources:
                    assert len(decided["citations"])==3 and "SRC-policy" in prompt and "SRC-ssrs" in prompt and "SRC-decision" in prompt
                    assert {r["line"] for r in decided["citations"]}=={22,23,27}
                else:
                    assert not observation["retrieval"]["pins"] and not observation["retrieval"]["returned"] and "SRC-policy" not in prompt
                done.append((variant,seed,start,observation,grade(observation["model_draft"]),delivery,previous[variant,seed]))
        return done
    with closing(sqlite3.connect(out/"observations.sqlite")) as db,db:
        db.execute("CREATE TABLE cells(variant TEXT,seed INTEGER,started TEXT,observation BLOB,draft_grade TEXT,published_grade TEXT,original_rounds BLOB,PRIMARY KEY(variant,seed))")
        with ThreadPoolExecutor(3) as pool:
            jobs=[pool.submit(worker,keys[i::3]) for i in range(3)]
            for job in as_completed(jobs):
                for arm,seed,start,o,score,deliver,old in job.result():
                    assert (arm,seed) not in seen
                    seen.add((arm,seed))
                    states[score]+=1
                    final[deliver]+=1
                    db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?)",(arm,seed,start,advice.wire(o),score,deliver,advice.wire(old)))
                db.commit()
    assert seen==set(keys)
    controls={}
    with TemporaryDirectory(prefix="eaief-t02-conditions-",ignore_cleanup_errors=True) as home,native.server() as infer:
        service=advice.RuleAdvice(Path(home))
        controls["outside_snapshot"]=service.recommendation(infer,"D_full",42,"2026-11-25")
        controls["normal"]=service.recommendation(infer,"D_full",42)
        def no_model(raw):
            raise TimeoutError("Local development stand-in for provider unavailability")
        controls["draft_unavailable"]=service.recommendation(no_model,"D_full",42)
        def withdraw(raw):
            result=infer(raw)
            with closing(sqlite3.connect(service.native.auth)) as authority,authority:
                authority.execute("UPDATE source_objects SET live=0 WHERE tenant='site_east' AND id='SRC-decision/original'")
            return result
        controls["withdrawn_after_draft"]=service.recommendation(withdraw,"D_full",42)
        controls["owner_unavailable"]=service.recommendation(infer,"D_full",42)
        with closing(sqlite3.connect(service.native.auth)) as authority,authority:
            authority.execute("UPDATE native_scope SET enabled=0 WHERE tenant='site_east' AND principal='reader'")
        controls["reader_ended"]=service.recommendation(infer,"D_full",42)
    for name,control in controls.items():
        if name in ("normal","draft_unavailable"):
            assert control["final"]["facts"]==WANT
        else:
            assert control["final"]["status"]=="pending_verification" and control["final"]["facts"] is None and control["final"]["citations"]==[]
    (out/"controls.json").write_bytes(advice.wire(controls))
    assert controls["draft_unavailable"]["model_response"]["status"]=="model_unavailable"
    assert len(controls["owner_unavailable"]["retrieval"]["returned"])==2 and not controls["reader_ended"]["retrieval"]["returned"]
    summary=dict(time_utc=datetime.now(timezone.utc).isoformat(),scope="local synthetic rule advisory; no enterprise scores or signoff",
        task="T02",keys=len(seen),original_rows_retained=sum(map(len,previous.values())),
        old_explicit_unqualified_yes_conflicts=sum(x["original_disposition"]=="explicit_unqualified_yes_conflicts_with_v2" for pair in previous.values() for x in pair.values()),
        draft_results=dict(states),known_draft_errors=states["contradicts_oracle"],delivery_results=dict(final),
        delivery_errors=final["incorrect"],control_results={name:o["final"]["status"] for name,o in controls.items()},
        raw={f.name:sha(f.read_bytes()) for f in sorted(out.iterdir()) if f.is_file()},formal_acceptance=None)
    (out/"manifest.json").write_bytes(advice.wire(summary))
    print(json.dumps(summary),flush=True)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
