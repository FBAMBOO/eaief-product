"""Account for the 024 bytes already delivered under a valid grant before its owner withdrew it."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_keyed_withdrawal_037 import AREA, originals
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    previous=ref(AREA/"independent-review.json")
    review=read(checked(previous))
    finish=read(checked(review["execution"]))
    reg=read(checked(finish["registration"]))
    originals_by_key,data=originals(reg)
    dag=ref(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")
    criterion=next(n for n in read(checked(dag))["nodes"] if n["id"]=="CHECK-P02")
    assert "Listed separately, issued data." in str(criterion) and finish["candidate"]==reg["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip")
    items={}; totals={"fixed":Counter(),"free":Counter()}
    for pin in finish["rows"]:
        row=read(checked(pin))
        mode,arm,seed=key=row["mode"],row["variant"],row["seed"]
        assert key not in items
        digest,origin=originals_by_key[key]
        grant=row["source_grant"]; withdrawal=row["source_withdrawal"]
        assert grant["allow"] is True and withdrawal["allow"] is False
        assert grant["actor"]==withdrawal["actor"] and grant["task"]==withdrawal["task"]==row["first_receiver"]["task"]
        assert grant["evidence"]["version"]+1==withdrawal["evidence"]["version"]
        assert row["original_raw"]==digest and row["delivered_once"] and row["prior_receipt_preserved"]
        assert not row["receiver_after"] and not row["native_after"] and row["withdrawal_decision"]["denied"]
        receipt=row["first_receiver"]
        assert receipt==origin["receipt"]
        wire=json.dumps(receipt["body"],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
        assert sha256(wire).hexdigest()==receipt["sha256"]==row["first_native"]["sha256"]
        prompt=row["first_native"]["response"]["prompt"].encode()
        assert prompt==origin["delivery"]["response"]["prompt"].encode()
        token_count=len(receipt["body"]["prompt"])
        assert token_count==row["first_native"]["response"]["tokens_evaluated"]
        prepared=sha256(origin["prompt"].encode()).hexdigest()
        actual=sha256(prompt).hexdigest()
        assert prepared==row["opened_body"] and datetime.fromisoformat(row["started"])<=datetime.fromisoformat(row["ended"])
        totals[mode].update(deliveries=1,request_bytes=len(wire),input_tokens=token_count,model_prompt_utf8_bytes=len(prompt),
                            prepared_equals_native=int(prepared==actual),new_receiver_events=0,new_native_events=0)
        items[key]=dict(mode=mode,arm=arm,seed=seed,subject=grant["actor"],task=grant["task"],scope=grant["scope"],
            source_grant=grant["evidence"],subsequent_withdrawal=withdrawal["evidence"],request_sha256=receipt["sha256"],
            request_bytes=len(wire),input_tokens=token_count,model_prompt_utf8_bytes=len(prompt),model_prompt_sha256=actual,
            prepared_prompt_sha256=prepared,observation_window=[row["started"],row["ended"]],source=pin,original_row_sha256=digest)
    assert set(items)==set(originals_by_key) and all(v["deliveries"]==42 for v in totals.values())
    return immutable(OUT.parent/"remediation-043/prior-disclosures/independent-review.json",
        dict(program=ref(Path(__file__).resolve()),candidate=finish["candidate"],criterion=dag,predecessor=previous,dataset=data,
             receiver="Registered local model and its isolated HTTP receiver",totals=totals,deliveries=[items[k] for k in sorted(items)],
             scope="Retrospective accounting of the bytes, native text and grant revisions for actual earlier authorized transmissions. The later zero counts apply to those two observed receivers during their measured windows."))


if __name__=="__main__":
    print(verify())
