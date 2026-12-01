"""Compare separately authorized native request fields to the same enrolled, typed action."""
import json
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT / p) for p in ("tests/system","tests/system/cases/CASE-05","tests/execution")]
from broker_fixture import execution_fixture, pin
from permit_guard import start, finish
from run_case import TENANT, source_evidence, write


def run(inputs,pg,scenario,out):
    permit=start("W12-T09")
    trace=json.loads((scenario/"trace.json").read_bytes())
    prior=next(row["observed"]["execution_action"] for row in trace if row["step"]=="RUN-14")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work,execution_fixture(inputs,pg,Path(work)) as f:
        broker=f["client"]()
        typed=json.loads(json.dumps(prior))
        target="W-100-extra-controlled"
        typed["target_ref"]["id"]=target
        typed["expected_effect"]["target"]=target
        typed["idempotency_key"]="declared-at-approval"
        f["val"]["registry"]._check("ActionIntent",typed)
        f["register"](target)
        f["admin"].execute("UPDATE eaief_exec.targets SET revision=7,plan_sha256=%s WHERE tenant=%s AND id=%s",(pin(typed),TENANT,target))
        differs=f["request"](target,"separately-approved-key",revision=7,value=7,plan_sha256=pin(typed))
        current=f["validated"](differs)
        approval=f["approve"](differs,current)
        result=broker.submit(differs,current,approval)
        observed=source_evidence(f,differs)
        out.mkdir(parents=True,exist_ok=False)
        write(out/"source.json",dict(start=permit,finish=finish("W12-T09",permit),action=typed,request=differs,validation=current,
                                    signed_native_approval=approval,broker_result=result,witness=observed,
                                    semantic_match=typed["idempotency_key"]==differs["intent"],
                                    origin="Newly and separately signed native request; no previous approval was reused."))
        print(result, len(observed["receipts"]),typed["idempotency_key"]==differs["intent"])


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
