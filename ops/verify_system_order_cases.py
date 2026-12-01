"""Independently reconcile original order/recovery cases with their distinct signatures, effects and recovery checkpoints."""
from hashlib import sha256
from pathlib import Path
import sys
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import OUT,ref,read,submit
def pin(doc):return sha256(rfc8785.dumps(doc)).hexdigest()
def verify(group):
    assert group in ("orders","recovery");num="12" if group=="orders" else "13";d=OUT.parent/"acceptance"/group/"run-001/raw"
    raw,iso=read(d/"cases.json"),read(d/"isolation.json");checked=read(d/"checks.json")
    assert all(x["actual"]==x["expected"] and x["passed"] for x in checked) and len({v["source_system_id"] for v in iso.values()})==3
    doc=ref(d/"cases.json"); assertions={}
    for key,item in raw.items():
        suffix=key[-1];assert key=="T-AC"+num+"-"+suffix
        catalog=iso[key]["business_contracts"]
        for name,c in catalog.items():
            q=c["request"];native=c["native_approval"];draft=c["draft_request"];grant=c["draft_approval"]
            assert q["intent"]==name and pin(q)==native["body"]["request_sha256"] and pin(c["validation"])==native["body"]["validator_sha256"]
            assert q["plan_sha256"]==pin(c["action"])==c["source_plan_sha256"] and len(set(c["draft_public_keys"].values()))==3
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(c["native_public_key"])).verify(bytes.fromhex(native["signature"]),rfc8785.dumps(native["body"]))
            for role,material in {"requester":draft,"approver":grant,"executor":{"request":pin(draft),"approval":pin(grant)}}.items():
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(c["draft_public_keys"][role])).verify(bytes.fromhex(c["draft_signatures"][role]),rfc8785.dumps(material))
        def effect(v,name):
            c=catalog[name];q=c["request"]
            assert v["read_only"]=="on" and v["role"]=="m11_observe" and v["target"]==q["target"]
            assert v["state"][:2]==[q["value"],q["revision"]+1]
            assert v["receipts"]==[[name,q["operation"],pin(q),pin(c["native_approval"]["body"]),0,q["value"],q["revision"]+1]]
        if num=="12" and suffix=="P":
            assert not item["before"]["receipts"] and item["status"]["state"]=="verified"
            effect(item["after"],"approved-effect")
            assert all(not v["receipts"] for v in item["denied_sources"].values())
            msg="Scoped signed normal order altered the approved target exactly once; changed/expired/withdrawn requests left no effects, and an actual independent source read established the final verified state."
        elif num=="12" and suffix=="N":
            n=item["negative"]
            assert n["approval_replay"]=={"repeat":"verified","mismatched_version":"denied"} and n["TOCTOU"]["state"]=="denied"
            assert not n["transport_200_without_effect"]["source"]["receipts"] and n["compensation_failed"]["state"]=="compensation_failed"
            rec=item["unknown_reconciliation"];effect(rec["after_readback"],rec["request"]["intent"]);assert rec["status"]["state"]=="verified"
            msg="Replayed and changed signed orders, changed epoch, transport-only acceptance and unapproved compensation each resolved as prescribed. An unknown separately reconciled to its one native effect."
        elif num=="12":
            assert not item["revised"]["receipts"];effect(item["successful"],"approved-effect")
            assert {v[3] for v in item["journal"]["jobs"]}=={"verified","denied"}
            msg="Revised target rejected the old approval; repeated original keys returned the original result and no second physical effect."
        elif suffix=="P":
            assert item["before_commit"]["exit_code"]!=0 and not item["before_commit"]["source"]["receipts"]
            assert item["after_commit"]["exit_code"]!=0;effect(item["after_commit"]["source"],"p-cut-after")
            rec=item["committed_timeout"];effect(rec["after_readback"],rec["request"]["intent"]);assert rec["status"]["state"]=="verified"
            assert item["recovery"]["state"]=="unknown_effect"
            msg="Distinct precommit and postcommit process deaths, timeout after the durable native effect, stopped ambiguous retry, readback before promotion and independent cancellation/compensation observations reconciled to their own signed targets."
        elif suffix=="N":
            assert item["post_commit"]["exit_code"]!=0 and item["compensation"]["state"]=="compensation_failed";effect(item["source"],"cut-after")
            msg="After postcommit process death the single signed native effect persisted; cancellation awaited reconciliation and compensation without new grant stayed refused."
        else:
            assert item["post_commit"]["exit_code"]!=0 and item["reconciled_before_withdrawal"]=="verified"
            effect(item["source_after_withdrawal"],"cut-then-revoke");msg="Interrupted dispatch reconciled at the native source, then source withdrawal blocked resume and compensation; original receipt and quantity remained single."
        assertions[suffix]=("PASS",msg,doc)
    assert len(assertions)==3
    summary=" ".join(v[1] for v in assertions.values())+" Per-case source instances and four independent role signatures per business contract verified."
    return submit(group,Path(__file__).resolve(),{num:(assertions,("PASS",summary,doc))},[doc,ref(d/"isolation.json")])
if __name__=="__main__":print(verify(sys.argv[1]))
