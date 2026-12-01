"""Check exported native M04/M05/M09 records without access to a service's private keys."""
from hashlib import sha256
import json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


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
    record("M09 exact keyed observations",[n["validation"]["validation"]["status"],n["source_readback"],n["artifact"]["rows"]],["pass",n["expected"],n["expected"]])
    record("M09 reopens the same task from a separate authority",n["specification"]["task_id"],summary["task"])
    for side in ("artifact","readback"):
        original=n["signed_originals"][side]
        body=original["canonical_utf8"].encode()
        payload=json.loads(body)
        public=n["specification"]["public_keys"][payload["issuer"]]
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(original["signature_hex"]),body)
        record(side+" Ed25519 signed body",payload,n["artifact" if side=="artifact" else "independent_observation"])
    v1,v2=chain["v1"],chain["v2"]
    record("single context lineage",
           [v1["reference"]["id"],v1["reference"]["revision"],v2["reference"]["revision"],v2["context"]["previous_revision"]],
           [v2["reference"]["id"],1,2,1])
    for label_v,p,expected in (("V1",v1,["limits","source","tool"]),("V2",v2,["limits","revision-note","source","tool"])):
        record(label_v+" context and source refs",sorted(d["kind"] for d in p["documents"]),expected)
        record(label_v+" evidence refs resolve to projected native rows",
               all(d["source_ref"]["tenant"]==d["evidence_ref"]["tenant"]==p["context"]["tenant"] and
                   d["evidence_ref"]["id"]==d["source_sha256"] for d in p["documents"]),True)
        projected=[json.loads(d["text"]) for d in p["documents"] if d["kind"]=="tool"][0]
        record(label_v+" read-only description with zero tool budget",
               [projected["operation"],projected["execution_authority"],p["context"]["budget"]["tool_calls"],p["context"]["tool_refs"]],
               ["impact",False,0,[]])
        receipt=p["receipt"]
        observed=receipt["observed"]
        record(label_v+" native model-input receiver",
               [observed["task"],observed["sha256"],len(observed["body"]["prompt"])],
               [summary["task"],receipt["body_sha256"],receipt["input_tokens"]])
    record("distinct model input without inference",[len(set(chain["receipts"])),chain["model_inference"]],[2,False])
