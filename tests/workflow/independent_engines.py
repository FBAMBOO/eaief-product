"""Reconcile raw checkpoint, queue, source-receipt and workflow-history observations in a W03 run."""
from collections import Counter
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


def audit(path):
    def read(name):return json.loads((path/name).read_bytes())
    def lines(name):return [json.loads(x) for x in gzip.decompress((path/name).read_bytes()).splitlines()]
    def sql(file,query):
        with closing(sqlite3.connect((path/file).as_uri()+"?mode=ro",uri=True)) as conn:return conn.execute(query).fetchall()
    result={}
    oracle={"before_running":("ready",False),"after_running":("running",False),"before_source_commit":("running",False),
            "after_source_commit":("running",True),"before_validating":("running",True),"after_validating":("validating",True),
            "before_completed":("validating",True),"after_completed":("completed",True)}
    pairs=lines("frozen-pairs/matched/pairs.jsonl.gz")
    assert len(pairs)==240 and Counter((r["cut"],r["repeat"]) for r in pairs)==Counter((k,i) for k in oracle for i in range(30))
    for row in pairs:
        checkpoint,effect=oracle[row["cut"]]
        for engine in ("temporal","db"):
            obs=row["engines"][engine]["observations"]
            first=obs["cut"]["after"];last=obs["resume"]["after"]
            assert obs["cut"]["exit"]!=0 and first["step"][0]==checkpoint and first["events"]==first["audit"]
            assert first["receipts"]==([["i",3,2]] if effect else []) and first["object"][0]==(3 if effect else 0)
            assert last["step"]==["completed",2,0] and last["object"]==[3,2,2] and last["receipts"]==[["i",3,2]]
            assert last["events"]==last["audit"]==["running","validating","completed"] and obs["resume"]["stale_accepted"] is False
    histories=lines("frozen-pairs/matched/temporal-events.jsonl.gz")
    assert len(histories)==240 and len({h["intent"] for h in histories})==240
    assert all(h["events"][-1]["eventType"]=="EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED" for h in histories)
    result.update(frozen_pairs=len(pairs),observed_exits=2*len(pairs),temporal_histories=len(histories),failure_shapes=len(oracle))
    hist=read("product-comparison/history.json")["events"]
    names=[e["eventType"].removeprefix("EVENT_TYPE_") for e in hist]
    before=names.index("ACTIVITY_TASK_COMPLETED"); signal=names.index("WORKFLOW_EXECUTION_SIGNALED")
    assert before<signal<names.index("ACTIVITY_TASK_COMPLETED",before+1)<names.index("WORKFLOW_EXECUTION_COMPLETED")
    assert [int(e["eventId"]) for e in hist]==list(range(1,len(hist)+1))
    for arm in ("direct","temporal"):
        folder="product-comparison/"+arm+"/"
        ledger=folder+"ledger.sqlite"
        state=sql(ledger,"SELECT id,state,fence FROM steps ORDER BY id")
        assert state==[("one","completed",2),("two","ready",0)]
        assert sql(ledger,"SELECT unit,capacity,held,spent FROM accounts ORDER BY unit")==[("calls",1,0,1),("tokens",6,0,6)]
        assert sql(ledger,"SELECT COUNT(*) FROM reservations")==[(0,)]
        ledger_states=[v[0] for v in sql(ledger,"SELECT state FROM events WHERE step='one' ORDER BY revision")]
        assert ledger_states==["ready","blocked","ready","running","blocked","ready","running","reconciling","validating","completed"]
        [(intent,step,fence,event,checksum,proof)]=sql(folder+"verified-receipts.sqlite","SELECT intent,step,fence,event,digest,receipt FROM effects")
        [(tenant,signed_event,signed_checksum,sig)]=sql(folder+"postgres/independent-effects.sqlite","SELECT tenant,event,digest,receipt FROM effects")
        assert (tenant,event,checksum,proof)==("wf_a",signed_event,signed_checksum,sig)
        chain=read(folder+"postgres/checkpoint-chain.json")
        submit=next(row for row in chain if row[3]["command"]=="submit")
        assert (submit[2]["submitted_event"],submit[2]["operation_key"],submit[2]["fence"],submit[2]["step_id"])==(event,intent,fence,step)
        assert checksum==sha256(rfc8785.dumps({"source":"source","marker":submit[3]})).hexdigest()
        key=bytes.fromhex(read(folder+"postgres/manifest.json")["public_receipt_key"])
        Ed25519PublicKey.from_public_bytes(key).verify(sig,rfc8785.dumps(dict(tenant=tenant,event_id=event,digest=checksum)))
        result[arm]=dict(event=event,receipt_sha256=sha256(sig).hexdigest(),quota_spent=[1,6],effect_rows=1,fence=2,states=ledger_states,pg_steps=len(chain))
    result["temporal_signal_checkpoint_order"]=names
    return result


if __name__=="__main__":print(json.dumps(audit(Path(sys.argv[1]).resolve()),indent=2))
