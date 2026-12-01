"""Produce a read-only description from a current ContextPackage and a scoped M04 waiver."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3

from ._package import canonical


def describe(context_service, context_ref, conditional_stage, *, operation="describe"):
    if operation != "describe":
        raise PermissionError("A conditional description only permits descriptive reporting")
    native = context_service.reopen(context_ref)
    original = native["context"]
    task = original["task_id"]
    gate = context_service.gate
    report = gate.evaluate(task,conditional_stage)
    if report["decision"] != "Conditional":
        raise PermissionError("No current conditional description")
    context_gate = gate.evaluate(task,original["stage"])
    binding = report["binding"]
    for key,value in context_gate["binding"].items():
        if key != "stage" and binding.get(key) != value:
            raise PermissionError("The context and waiver belong to different task bindings")
    with closing(sqlite3.connect(gate.authority,uri=True)) as connection:
        tenant,subject,serial,raw = gate._source(connection,task,conditional_stage)
    if (tenant != original["tenant"] or subject != original["subject_ref"] or
            serial != report["source_revision"] or sha256(raw.encode()).hexdigest() != report["source_sha256"]):
        raise PermissionError("The authoritative waiver changed")
    source=json.loads(raw)
    if source.get("allowed_conditional_operations") != ["describe"]:
        raise PermissionError("The source did not authorize a descriptive projection")
    gaps={row["requirement"]:row for row in report["gaps"]}
    assumptions=[]
    sources={}
    gap_refs=[]
    def retain(kind,value):
        pin=sha256(canonical(value)).hexdigest()
        sources[pin]=value
        return dict(tenant=tenant,kind=kind,id=pin,revision=serial)
    for requirement,gap in gaps.items():
        chosen = report["results"][requirement].get("waiver")
        waivers = [w for w in source.get("waivers",[]) if chosen and w.get("id")==chosen
                   and w.get("requirement")==requirement and w.get("binding")==binding]
        if len(waivers)!=1 or not isinstance(waivers[0].get("assumption"),str) or not waivers[0]["assumption"].strip():
            raise PermissionError("Missing or ambiguous current assumption")
        waiver=waivers[0]
        assumptions.append(dict(id=chosen,statement=waiver["assumption"],scope=original["scope"],
                                impact=gap["impact"],expires_at=datetime.fromtimestamp(waiver["expires"],timezone.utc).isoformat(),
                                waiver_ref=retain("waiver",waiver)))
        gap_refs.append(retain("gap",dict(gap,task=task,binding=binding,source_revision=serial)))
    if not assumptions:raise PermissionError("No explicit applicable waiver")
    # The original context is immutable. The report carries a separately typed read-only projection.
    context=dict(original,assumptions=[*original["assumptions"],*assumptions],
                 unresolved_gap_refs=[*original["unresolved_gap_refs"],*gap_refs],tool_refs=[])
    context_service.catalog.registry._check("ContextPackage",context)
    if (context_service.reopen(context_ref)["semantic_sha256"]!=native["semantic_sha256"] or
            gate.evaluate(task,conditional_stage)["receipt_id"]!=report["receipt_id"]):
        raise PermissionError("Sources or waiver changed before delivery")
    return dict(schema="eaief-conditional-description-v1",task=task,scope=binding,operation="describe",
                original_status="incomplete",allowed_operations=["describe"],context_ref=context_ref,
                gate_receipt=report["receipt_id"],projection=context,source_records=sources,
                output=dict(observations=[r["text"] for r in native["documents"]],
                            assumptions=[r["statement"] for r in assumptions],unresolved=list(gaps.values())))
