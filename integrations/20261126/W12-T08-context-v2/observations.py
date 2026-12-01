"""Check exported native M04/M05/M09 records without access to a service's private keys."""
from hashlib import sha256
import json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


def verify_chain(label,summary,check):
    chain=summary["context_chain"]
    def record(name,got,want):check(label+" "+name,got,want)
    record("task and source pin",[chain["task_id"],chain["source_sha256"]],[summary["task"],summary["source_sha256"]])
    record("initial stage blocks without qualified evidence",chain["initial_gate"]["decision"],"Blocked")
    record("all bound predicates support descriptive stage",
           [len(chain["qualification_predicates"]),all(chain["qualification_predicates"].values()),chain["descriptive_gate"]["decision"]],
           [12,True,"Ready"])
    record("staffing authority and fairness outstanding",
           [chain["staffing_gate"]["decision"],sorted(row["requirement"] for row in chain["staffing_gate"]["gaps"]),chain["staffing_authorized"]],
           ["Blocked",["CAP-04:G2:capacity","CAP-04:G2:fairness"],False])
    n=chain["numeric_validation"]
    spec=n["specification"]
    validation=n["validation"]["validation"]
    record("M09 exact keyed observations",[n["validation"]["validation"]["status"],n["source_readback"],n["artifact"]["rows"]],["pass",n["expected"],n["expected"]])
    record("M09 reopens the same task from a separate authority",n["specification"]["task_id"],summary["task"])
    record("M09 signing roles and distinct keys",
           [spec["producer"],spec["observer"],spec["public_keys"][spec["producer"]]!=spec["public_keys"][spec["observer"]]],
           ["artifact-writer","receipt-reader",True])
    record("M09 exact subject, source, keyed gold and task-bound plan",
           [spec["subject_ref"],spec["watermark"],spec["gold_sha256"],spec["plan_ref"],n["plan"]["id"]],
           [validation["subject_ref"],summary["source_sha256"],sha256(rfc8785.dumps(n["expected"])).hexdigest(),n["plan"],summary["task"]+"/query"])
    records={}
    for side in ("artifact","readback"):
        original=n["signed_originals"][side]
        body=original["canonical_utf8"].encode()
        payload=json.loads(body)
        public=n["specification"]["public_keys"][payload["issuer"]]
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(original["signature_hex"]),body)
        record(side+" Ed25519 signed body",payload,n["artifact" if side=="artifact" else "independent_observation"])
        record(side+" bound receipt and numeric source",
               [payload["issuer"],payload["subject_ref"],payload["plan_digest"],payload["watermark"],payload["test_version"],
                rfc8785.dumps(payload["rows"])==rfc8785.dumps(n["source_readback"])==rfc8785.dumps(n["expected"])],
               [spec["producer" if side=="artifact" else "observer"],spec["subject_ref"],spec["plan_digest"],summary["source_sha256"],spec["test_version"],True])
        records[side]=sha256(body).hexdigest()
    record("independent receipt binds registered artifact",
           [n["independent_observation"]["artifact_sha256"],spec["artifact_sha256"]],[records["artifact"]]*2)
    record("M09 evidence refs bind exact signed bodies",sorted(e["id"] for e in validation["evidence_refs"]),sorted(records.values()))
    v1,v2=chain["v1"],chain["v2"]
    gaps=chain["gap_authority"]
    selected=gaps["current"]
    mapping=selected["policy"]
    native=[g["reference"] for g in selected["unresolved"]]
    record("M04 holds the two open staffing requirements",sorted(g["body"]["requirement_id"] for g in selected["unresolved"]),
           ["CAP-04:G2:capacity","CAP-04:G2:fairness"])
    record("the gap reader used the same task and authoritative M04 receipt",
           all(g["body"]["task_id"]==summary["task"] and g["body"]["tenant"]==v1["context"]["tenant"] and
               g["body"]["id"]==g["reference"]["id"] and g["body"]["revision"]==g["reference"]["revision"] and
               g["body"]["state"]=="open" and g["receipt_id"]==chain["staffing_gate"]["receipt_id"]
               for g in selected["unresolved"]),True)
    record("initial gap register matches the original profile decision",
           [len(gaps["initially_observed"]),gaps["initial_receipt"]],[len(chain["initial_gate"]["gaps"]),chain["initial_gate"]["receipt_id"]])
    record("single context lineage",
           [v1["reference"]["id"],v1["reference"]["revision"],v2["reference"]["revision"],v2["context"]["previous_revision"]],
           [v2["reference"]["id"],1,2,1])
    for label_v,p,expected in (("V1",v1,["limits","source","tool"]),("V2",v2,["limits","revision-note","source","tool"])):
        record(label_v+" context and source refs",sorted(d["kind"] for d in p["documents"]),expected)
        record(label_v+" formal unresolved refs from the current gate",p["context"]["unresolved_gap_refs"],native)
        record(label_v+" business policy and native ACL epoch",
               [p["context"]["policy_epoch"],set(v["acl_epoch"] for v in p["context"]["snapshot_vector"])=={str(mapping["acl_epoch"])}],
               [mapping["business_version"],True])
        suffix=json.dumps(selected,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        record(label_v+" independently resolved policy and full gaps in real prompt",suffix in p["prompt"],True)
        record(label_v+" evidence refs resolve to projected native rows",
               all(d["source_ref"]["tenant"]==d["evidence_ref"]["tenant"]==p["context"]["tenant"] and
                   d["evidence_ref"]["id"]==d["source_sha256"] for d in p["documents"]),True)
        projected=[json.loads(d["text"]) for d in p["documents"] if d["kind"]=="tool"][0]
        record(label_v+" read-only description with zero tool budget",
               [projected["operation"],projected["execution_authority"],p["context"]["budget"]["tool_calls"],p["context"]["tool_refs"]],
               ["impact",False,0,[]])
        receipt=p["receipt"]
        observed=receipt["observed"]
        raw=json.dumps(observed["body"],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
        record(label_v+" native model-input receiver",
               [observed["task"],observed["strategy"],observed["sha256"],receipt["body_sha256"],
                chain["receipts"][0 if label_v=="V1" else 1],len(observed["body"]["prompt"])],
               [summary["task"],"full",*([sha256(raw).hexdigest()]*3),receipt["input_tokens"]])
    record("distinct model input without inference",[len(set(chain["receipts"])),chain["model_inference"]],[2,False])
