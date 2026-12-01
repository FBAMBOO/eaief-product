"""Replay retained model responses at the actual advice receiver without making new model requests."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"integrations/20261130/analysis-workspace"))
import advice

def run(out):
    regime=out.parent/"budget-regimes/observations.sqlite"
    candidate=ROOT/"evidence/reference-revision/20261130/reference-product-004/EAIEF-REF.zip"
    with ZipFile(candidate) as z:
        assert z.read("integrations/20261130/analysis-workspace/advice.py")==Path(advice.__file__).read_bytes()
    with closing(sqlite3.connect(regime.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        pairs=db.execute("SELECT task,arm,seed,protocol,response,observation FROM runs WHERE arm IN ('baseline','A_RAG') ORDER BY task,seed,protocol,arm").fetchall()
    assert len(pairs)==288
    rows=[]
    with TemporaryDirectory(prefix="eaief-evidenced-advice-") as scratch:
        product=advice.RuleAdvice(Path(scratch))
        for task,arm,seed,protocol,raw,obs in pairs:
            native=json.loads(raw)
            assert sha256(raw).hexdigest()==json.loads(obs)["response_sha256"] and native["content"].strip()=="Y"
            reply=product.recommendation(lambda _:native,arm,seed)
            final=reply["final"]
            assert reply["draft_authority"] is False and reply["model_response"]==native
            if arm=="baseline":
                assert final["status"]=="pending_verification" and not final["citations"] and final["facts"] is None
            else:
                assert final["status"]=="cited" and final["facts"]==dict(numerator="exclude",denominator="exclude",legacy_denominator="include",repair="unknown")
                assert {(r["key"],r["revision"]) for r in final["citations"]}==set((k,v) for k,v,_ in advice.SOURCES)
            rows.append(dict(input_task=task,actual_consumer_question=reply["question"],arm=arm,seed=seed,protocol=protocol,
                             raw_response_sha256=sha256(raw).hexdigest(),native_draft_authority=False,
                             product_status=final["status"],facts=final["facts"],citations=[r["sha256"] for r in final["citations"]]))
    with out.open("x",encoding="utf8") as f:json.dump(dict(candidate=sha256(candidate.read_bytes()).hexdigest(),method="One real public policy-advice consumer, registered T02. Feed the stored raw output at its receiver, hold model text constant, compare legitimately present/absent sources. No additional inference, rights or historical labels changed.",
               baseline_waiting=144,source_backed_cited=144,rows=rows),f,indent=2,ensure_ascii=False)

if __name__=="__main__":run(Path(sys.argv[1]).resolve())
