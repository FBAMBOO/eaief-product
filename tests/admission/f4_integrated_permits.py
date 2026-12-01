"""Replay the original November 26 permit archive at receipt time and at the first reviewed retest release."""
import base64
from datetime import datetime
from graphlib import TopologicalSorter
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
import project_dispatch as project
from f4_integrations import PROTOCOLS
from f4_preparation import build_f4_catalog
from f4_permits import validate


def run():
    folder=project.DEST
    first=folder/"permit-inputs/bbd1511aaec3439bf926a6e8695c01da091c8cd813c15c57873eec85a6ff239a.json"
    archive=json.loads(first.read_bytes())
    original,source,_=[base64.b64decode(b,validate=True) for b in archive["originals"]]
    received=datetime.fromisoformat(json.loads(source)["received_at"])
    dag=json.loads(original)["dag_sha256"]
    before=build_f4_catalog(ROOT,dag,registry_ref=archive["registry"],at=received)
    rows=validate(original,before,now=received)["decisions"]
    assert len(rows)==38 and all("integration_build" not in r["target"] for r in rows)
    receipts=project.CASE/"f4-remediation/decisions"
    intake=json.loads((receipts/"77f1788528cac3b51a03bf25d64cbf3c938d56e0dd0ab1afb5d388c1df946ed6.json").read_bytes())
    dates={}
    for path in PROTOCOLS.glob("*.json"):
        data=json.loads(path.read_bytes())
        dates.setdefault(data["node_id"],[]).append(datetime.fromisoformat(data["registered_at"]))
    at=max(min(dates[k]) for k in ("W12-T08","W12-T09"))
    after=build_f4_catalog(ROOT,dag,registry_ref=intake["registry"],at=at)
    by_key={r["node_id"]:r for r in after["items"]}
    api,nodes,*_=project.frozen()
    deps={k:list(v["deps"]) for k,v in nodes.items()}
    changed=[]
    for old in rows:
        key=old["node_id"]
        row=by_key[key]
        offer=row["permit_offer"]
        assert row["registered_permit"]["target_sha256"]==old["target_sha256"]
        if offer["target_sha256"]!=old["target_sha256"]:
            changed.append(row["card_id"])
            release=offer["target"]["integration_build"]
            assert release["node_id"]==row["card_id"] and release["retest_protocol"]["build_receipt"]==release["receipt_sha256"]
            assert offer["eligible"] and not offer["conditions"]
        deps[key].extend(offer["target"]["product_subjects"])
    assert set(changed)=={"W12-T08","W12-T09"}
    assert set(TopologicalSorter(deps).static_order())==set(nodes)
    try:
        validate(original,after,now=at)
    except ValueError as error:
        assert "Changed" in str(error)
    else:
        raise AssertionError("Historical grant passed for a different build")
    print(json.dumps(dict(historical_permits=len(rows),changed_targets=sorted(changed),acyclic_nodes=len(nodes),
                          replaced_grants_rejected=True,permits_issued=0)))


if __name__=="__main__":
    run()
