"""Repeat release 011's query experiment and verify release 012's native source preimages."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import query_archive_impact as experiment
from reference_dispatch import RUN, atomic, encoded, ref, require


def pin(value):
    data=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return sha256(data).hexdigest()


def run():
    out=RUN/"context-origin-impact-012"
    out.mkdir(exist_ok=True)
    experiment.OUT=out/"collection"
    experiment.TARGET=RUN/"reference-product-012/EAIEF-REF.zip"
    experiment.PRIOR=RUN/"query-archive-impact-011/registered-keys-011.jsonl.gz"
    protocol=out/"registered.json"
    plan=encoded({"candidate":ref(experiment.TARGET),"predecessor":ref(experiment.PRIOR),
                  "collector":ref(Path(experiment.__file__).resolve()),"validator":ref(Path(__file__).resolve()),
                  "expect":"126 actual successful queries. Every stored context commitment must equal the independent hash of the captured canonical semantic object, context grant and native catalog rows. Retain the other 882 key receipts."})
    if protocol.exists():
        require(protocol.read_bytes()==plan,"Protocol changed")
    else:
        atomic(protocol,plan)
    experiment.run()
    store=experiment.OUT/"executions.sqlite"
    count=documents=metric_witnesses=0
    with closing(sqlite3.connect(store.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as archive:
        for receipt,raw in archive.execute("SELECT sha256,body FROM executions"):
            row=json.loads(raw)
            origins=row["context_origins"]
            require(row["schema"]==2 and sha256(raw).hexdigest()==receipt and
                    pin(origins["semantic"])==row["proposal"]["context_pin"] and
                    pin(origins["grant"]["body"])==origins["semantic"]["authority"]["grant_sha256"],
                    "Context authority cannot be reopened")
            for document in row["documents"]:
                source=origins["origins"][document["source_ref"]["id"]]
                require(pin(source["body"])==document["evidence_ref"]["id"],"Source bytes do not match context")
                documents+=1
            require(set(row["metric"]["roots"])==set(row["metric_origins"]),"Missing metric authority")
            for expected,witness in row["metric_origins"].items():
                require(pin(witness["body"])==expected,"Metric grant digest mismatch")
                metric_witnesses+=1
            count+=1
    require((count,documents,metric_witnesses)==(126,630,126),"Incomplete origin checks")
    # The common collector's original filename remains inside its own evidence directory.
    index=out/"registered-keys-012.jsonl.gz"
    atomic(index,(experiment.OUT/"registered-keys-011.jsonl.gz").read_bytes())
    atomic(out/"impact.json",encoded({"candidate":ref(experiment.TARGET),"protocol":ref(protocol),"prior":ref(experiment.PRIOR),
        "index":ref(index),"raw":ref(store),"collection":ref(experiment.OUT/"impact.json"),"observed_queries":count,
        "verified_context_preimages":count,"verified_source_documents":documents,"verified_metric_witnesses":metric_witnesses,
        "retained_prior_keys":882,"prior_model_responses_on_affected_keys":252,"formal_business_scores":0}))
    print("126 complete context commitments, 630 native documents, 126 metric witnesses")


if __name__=="__main__":
    run()
