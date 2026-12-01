"""Reconcile old receipts to the revised graph; produce a proposal, never an acceptance."""
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import sys

OPS = Path(__file__).resolve().parent
sys.path.insert(0,str(OPS))
from project_dispatch import ROOT, DEST, frozen
from generate_reference_revision import OUTPUT, canonical, digest, pretty

GOV = ROOT / "evidence/reference-revision/20261130/governance"
GAPS = {
    "CHECK-P01":"Complete P01.5 version compatibility, operational visibility and support strategy with reference host, actual SDK/ client and permission consumer matrix.",
    "CHECK-P04":"Check the recall and disagreement of P04.5 by reference business independent pre-registration, sealed preservation obligations and authoritative rules.",
    "W06-T03":"Submits the same version of recapable data, pre-registered Q06 weights and non-defunct communities, independent standard answers, actual tests token and cost, independent scores.",
    "W12-A10":"Add the three original cases to the new reference object for assertion, construction, version, watermark, different identities, real CI/receiver, regression and right to confirm receipt.",
}


def read(path):
    return json.loads(path.read_bytes())


@lru_cache(maxsize=None)
def checked(path, pin):
    with path.open("rb") as stream:
        assert file_digest(stream,"sha256").hexdigest()==pin, path
    return path


def relative(ref):
    path=checked(DEST/ref["path"],ref["sha256"])
    return {"path":path.relative_to(ROOT).as_posix(),"sha256":ref["sha256"]}


def run():
    registry_ref=read(GOV/"owner-direction.json")["prior_registry"]
    reg=read(checked(ROOT/registry_ref["path"],registry_ref["sha256"]))
    manifest=read(OUTPUT/"manifest.json")
    nr=read(checked(OUTPUT/"dispatch/dag.json",manifest["files"]["dispatch/dag.json"]))
    nodes={r["id"]:r for r in nr["nodes"]}
    api, old, order, dag, _ = frozen()
    now=datetime.now(timezone.utc)
    assert reg["dag_sha256"]==dag
    states=api["evaluate"](old,order,reg["records"],reg["binding"],DEST,now)
    rows, gaps = {}, {}
    for key,state in states.items():
        if key not in reg["records"] and not key.startswith("BOUND-"):
            continue
        node=nodes[key]
        row={"predecessor_receipt":state["receipt_digest"],"criterion_sha256":digest(canonical(node)),
             "prior_evidence_mode":node["prior_evidence_mode"]}
        if state["status"]!="ACCEPTED":
            gaps[key]={"state":state["status"],"requires":GAPS[key],
                       "source":relative(reg["records"][key]["evidence"]["subject"])}
            continue
        if key.startswith("BOUND-"):
            row.update(scope="G1-r1 History in force" + key.removeprefix("BOUND-") + "The exact sub-range.",
                subject_sha256=node["detail"]["subject_sha256"],source="E3/governance/effective.json",
                source_sha256=read(OUTPUT/"source-pins.json")["E3/governance/effective.json"])
        else:
            entity=reg["records"][key]
            refs={k:relative(v) for k,v in entity["evidence"].items()}
            assert refs["subject"]["sha256"]==entity["subject_sha256"]
            assert entity["binding"]==reg["binding"] and entity["upstream_receipts"]==state["upstream_receipts"]
            assert entity["producer_id"]!=entity["reviewer_id"]
            row.update(scope="Reuse Only"+key+"Approved existing object, operation and actual test version"+entity["subject_sha256"]+".",
                subject_sha256=entity["subject_sha256"],original_evidence=refs,upstream_receipts=state["upstream_receipts"],
                issued_at=entity["issued_at"],expires_at=entity["expires_at"])
            if "authority" in refs:
                auth=read(ROOT/refs["authority"]["path"])
                assert auth["binding"]==reg["binding"] and auth["subject_sha256"]==entity["subject_sha256"]
                objects=auth["object_manifest"]
                assert set(state["grants"])=={digest(canonical(obj)) for obj in objects}
                row["bound_objects"]=[]
                for obj in objects:
                    assert all(obj.get(k) for k in ["account","adapter","environment","operation","site","source","tenant","version"])
                    entry={"manifest_sha256":digest(canonical(obj)),
                           "environment":obj["environment"],"site":obj["site"],"version":obj["version"],
                           "source_sha256":digest(canonical(obj["source"])),"operation_sha256":digest(canonical(obj["operation"])),
                           "account_sha256":digest(canonical(obj["account"]))}
                    if node["level"]=="F4_TEST_PERMISSION":
                        target=read(ROOT/refs["subject"]["path"])
                        assert all(obj[k]==v for k,v in target["manifest"].items())
                        assert target["scope_id"]==entity["scope_id"] and obj["version"]=="sha256:"+entity["subject_sha256"]
                        assert datetime.fromisoformat(obj["window_start"]) <= now < datetime.fromisoformat(obj["window_end"])
                        assert obj["window_end"]==entity["expires_at"] and obj["oracle_sha256"]
                        assert "Segregation" in obj["environment"] or "sim" in obj["environment"].lower()
                        entry.update(window_start=obj["window_start"],window_end=obj["window_end"],oracle_sha256=obj["oracle_sha256"])
                    row["bound_objects"].append(entry)
            if node["level"]=="F4_TEST":
                card=old[key]["detail"].get("execution_card",key)
                if key.startswith("SYS-"):
                    card=old[key]["deps"][0]
                permit="S-SCOPE-"+card
                assert states[permit]["status"]=="ACCEPTED"
                bound=reg["records"][permit]["evidence"]["authority"]
                row.update(scope="Only the tested version of the original receipt, the authorized object and the input protocol are allowed.",
                           covered_by=permit,scope_authority=relative(bound),
                           new_or_broader_candidate_requires_reassessment=True)
        rows[key]=row
    assert len(rows)==304 and set(gaps)==set(GAPS)
    return {"baseline":manifest["candidate_sha256"],"registry":registry_ref,"producer":"Codex /root/formalchange",
            "scope_rule":"The execution evidence and valid permissions are available only in the original binding operation, version, reference kit/ source and window. The new candidate or complete is subject to separate standard coverage and independent review.",
            "rows":rows,"not_reusable":gaps}


if __name__=="__main__":
    raw=pretty(run())
    dest=GOV/"reuse-proposal.json"
    if dest.exists():
        if dest.read_bytes()!=raw:raise SystemExit("Proposal changed")
    else:
        with dest.open("xb") as fp:fp.write(raw)
    print(digest(raw))
