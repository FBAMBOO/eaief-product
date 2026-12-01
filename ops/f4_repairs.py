"""Verify exact isolated remediation candidates and owner replies without issuing a stage acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

OPS = Path(__file__).resolve().parent
ROOT = OPS.parent
sys.path.insert(0, str(OPS))
from check_confirmation import MAX_BYTES, decode
from incremental_decisions import fingerprint
from project_dispatch import sha, check

PACKET = ROOT/"evidence/admission/project-development/f4-remediation/packet.json"
DISPATCH = ROOT/"evidence/admission/project-development/dispatch"


def packet_paths():
    return [p for p in [PACKET,*sorted((PACKET.parent/"packets").glob("*.json"))] if p.is_file()]


def load_packet(pin=None):
    if not PACKET.exists():
        return None
    target=PACKET
    if pin is not None and pin!=sha(PACKET.read_bytes()):
        check(isinstance(pin,str) and len(pin)==64 and all(c in "0123456789abcdef" for c in pin),"Batch correction invalid")
        target=PACKET.parent/"packets"/(pin+".json")
        check(target.is_file() and sha(target.read_bytes())==pin,"Revisions No batch exists or the original is changed")
    raw_packet=target.read_bytes()
    packet = decode(raw_packet)
    current = decode((DISPATCH/"current.json").read_bytes())
    ref = current["registry"]
    raw = (DISPATCH/ref["path"]).read_bytes()
    check(sha(raw) == ref["sha256"], "Project ledger summary not consistent")
    record = decode(raw)
    check(packet["binding"] == record["binding"] and packet["dag_sha256"] == record["dag_sha256"],
          "The candidate does not match the item or the task map")
    for item in packet["items"]:
        for f in item["files"]:
            path = (ROOT/f["path"]).resolve()
            check(path.is_relative_to(ROOT) and sha(path.read_bytes()) == f["sha256"], "The original has been changed")
        check(item["target_sha256"] == fingerprint({k:v for k,v in item.items() if k!="target_sha256"}), "Fix Object Digit")
        historic = record["records"].get(item["node_id"], {})
        item["pending"] = (historic.get("subject_sha256") == item["failed_subject"] and
                           historic["status"] in ("REWORK","INCONCLUSIVE"))
    from repair_intake import decisions
    result = dict(packet_sha256=sha(raw_packet), **packet)
    filed = decisions(result)
    for item in result["items"]:
        receipt = filed.get(item["node_id"])
        if receipt and receipt["target_sha256"] == item["target_sha256"]:
            item["registered_decision"] = receipt
            item["pending"] = item["pending"] and receipt["decision"] != "APPROVE"
    return result


def all_packets():
    return [load_packet(None if path==PACKET else path.stem) for path in packet_paths()]


def pending_batch():
    packets=all_packets()
    active=[p for p in packets if any(i["pending"] for i in p["items"])]
    return (active or packets or [None])[-1]


def approved_item(node, *, receipt=None, target=None):
    candidates=[item for packet in all_packets() for item in packet["items"]
                if item["node_id"]==node and item.get("registered_decision",{}).get("decision")=="APPROVE" and
                (receipt is None or item["registered_decision"]["receipt_sha256"]==receipt) and
                (target is None or item["target_sha256"]==target)]
    check(len(candidates)==1,"Unable to find only approved fixes")
    return candidates[0]


def validate(raw):
    check(len(raw) <= MAX_BYTES, "Response in excess of receipt limit")
    doc = decode(raw)
    packet = load_packet(doc.get("packet_sha256") if isinstance(doc,dict) else None)
    check(packet is not None and isinstance(doc,dict) and set(doc)=={"schema","packet_sha256","dag_sha256","exported_at","decisions"} and
          doc["schema"]=="eaief-isolated-remediation-decisions-v1" and
          doc["packet_sha256"]==packet["packet_sha256"] and doc["dag_sha256"]==packet["dag_sha256"],
          "Amended decision not bound to current version and taskchart")
    check(isinstance(doc["exported_at"],str), "export time invalid")
    issued = datetime.fromisoformat(doc["exported_at"].replace("Z","+00:00"))
    check(issued.tzinfo is not None and issued <= datetime.now(timezone.utc), "export time invalid")
    available = {i["node_id"]:i for i in packet["items"] if i["pending"] or
                 i.get("registered_decision",{}).get("response_sha256") == sha(raw)}
    decisions = doc["decisions"]
    check(isinstance(decisions,list) and 0<len(decisions)<=len(available), "Please answer the question item by item")
    seen = set()
    for answer in decisions:
        check(isinstance(answer,dict) and set(answer)=={"node_id","target_sha256","decision"} and isinstance(answer["node_id"],str) and answer["node_id"] in available and
              answer["node_id"] not in seen and answer["target_sha256"]==available[answer["node_id"]]["target_sha256"] and
              answer["decision"] in ("APPROVE","DEFER","RETURN"), "Modify Decision Repeating or Object Unmatched")
        seen.add(answer["node_id"])
    return doc


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--register":
        from repair_intake import register
        print(register(sys.argv[2]))
        sys.exit(0)
    with Path(sys.argv[1]).open("rb") as stream:
        raw = stream.read(MAX_BYTES+1)
    result=validate(raw)
    filed={i["node_id"]:i.get("registered_decision",{}) for i in load_packet(result["packet_sha256"])["items"]}
    print(json.dumps(dict(objects=len(result["decisions"]),packet_sha256=result["packet_sha256"],
                          registered=all(filed[r["node_id"]].get("response_sha256")==sha(raw) for r in result["decisions"]))))
