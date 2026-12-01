"""Verify the installed 018 approval payload, public signatures and target readback."""
from collections import Counter
from pathlib import Path
import sys
from zipfile import ZipFile

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, ref, read, checked, classify, save
from verify_system_gate_findings import database
from verify_system_reuse import digest


def verify():
    base = OUT.parent/"findings/W12-F06/run-002"
    reg, end = ref(base/"registration.json"), ref(base/"end.json")
    p, e = read(checked(reg)), read(checked(end))
    assert e["registration"] == reg and p["registered_at"] <= e["started_at"] <= e["ended_at"] <= p["until"]
    raw = list(e["raw"])
    for pin in raw:
        checked(pin)
    old = ref(OUT/"finding-F06-016-r2.json")
    inspected = read(checked(old))["reviewed_source_digests"]
    with ZipFile(checked(p["candidate"])) as archive:
        assert all(digest(archive.read(path)) == pin for path,pin in inspected.items())
    raw.append(old)
    for name in ("orders-018-orders", "orders-018-recovery", "ac10-system-018", "acceptance-018-AC09"):
        pin = ref(OUT/(name+".json"))
        source = read(checked(pin))
        assert source["run_binding"]["candidate"] == p["candidate"] and any(n["status"] == "PASS" for n in source["nodes"].values())
        raw.append(pin)
    o = read(base/"observations.json")
    keys = o["public"]
    assert len(set(keys.values())) == 3
    for role,obj,wire,pin,signature in zip(("requester","approver","executor"),o["objects"],o["canonical"],o["canonical_sha256"],o["signatures"],strict=True):
        data = rfc8785.dumps(obj)
        assert data == wire.encode("utf8") and digest(data) == pin
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[role])).verify(bytes.fromhex(signature),data)
    request, approval, dispatch = o["objects"]
    assert dispatch == dict(request=o["canonical_sha256"][0],approval=o["canonical_sha256"][1]) and approval["request"] == dispatch["request"]
    assert request["subject"] == approval["subject"] == "requester" and request["environment"] == "isolated-sim"
    assert request["revision"] == 7 and request["epoch"] == 3 and request["params"] == {"quantity":1}
    assert Counter(o["replies"]) == {"committed":1,"already-committed":3} and o["expired"] == "denied"
    db = base/"source.sqlite"
    rows = database(db,"select tenant,operation,target,request_sha256,approval_sha256,quantity from approval_effect")
    assert rows == [(request["tenant"],request["operation"],request["target"],dispatch["request"],dispatch["approval"],1)]
    assert dict(database(db,"select outcome,count(*) from approval_audit group by outcome")) == {"committed":1,"already-committed":3,"denied":1}
    graph = {n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes = {}
    classify(nodes, graph, "W12-F06", "PASS",
        "Three typed plan and approval modules match the independently inspected architecture. Same-package numeric, engineering, approval and recovery routes ran. JCS bytes verified against three separate role signatures. Four concurrent deliveries produced exactly one signed target effect, three idempotent reads and one documented expiry denial.",ref(base/"observations.json"))
    return save("finding-F06-018", dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg, execution=end, recalculator=ref(Path(__file__).resolve()), nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["cards"],runner=p["runner"],raw=raw,registered_at=p["registered_at"],
                         started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))


if __name__ == "__main__":
    print(verify())
