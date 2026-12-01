"""Bind a local system test to a live frozen dispatch decision and its approved product subjects."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
import project_dispatch as dispatch

_ac13_review = ContextVar("ac13_independent_review", default=False)


@contextmanager
def independent_ac13_review():
    """Reopen only the existing AC-13 permit for its three frozen independent witness nodes."""
    token = _ac13_review.set(True)
    try:
        start_binding = start("W12-A13")
        yield start_binding
        finish("W12-A13", start_binding)
    finally:
        _ac13_review.reset(token)


def start(node_id, *, build=None, witness_node=None):
    api, nodes, order, dag, _ = dispatch.frozen()
    folder = dispatch.DEST
    pointer = json.loads((folder / "current.json").read_bytes())

    def read(ref):
        path = (folder / ref["path"]).resolve()
        dispatch.check(path.is_relative_to(folder.resolve()), "Evidence outside the project")
        data = path.read_bytes()
        dispatch.check(dispatch.sha(data) == ref["sha256"], "Changed evidence: " + ref["path"])
        return json.loads(data)

    registry = read(pointer["registry"])
    dispatch.check(registry["dag_sha256"] == dag and registry["binding"] == pointer["binding"],
                   "Project or DAG changed")
    parents = nodes[node_id]["deps"]
    permit = "S-SCOPE-" + node_id
    dispatch.check(permit in parents, "Task has no direct named F4 permit")
    now = datetime.now(timezone.utc)
    records = registry["records"]
    states = api["evaluate"](nodes, order, records, registry["binding"], folder, now)
    review_nodes = []
    if witness_node is not None or (node_id == "W12-A13" and _ac13_review.get()):
        all_witnesses = ["SYS-T-AC13-" + suffix for suffix in ("P", "N", "R")]
        dispatch.check(node_id == "W12-A13" and (witness_node is None or witness_node in all_witnesses),
                       "Expected an AC-13 independent witness")
        review_nodes = [witness_node] if witness_node is not None else all_witnesses
        dispatch.check(states[node_id]["status"] == "ACCEPTED", "The independently witnessed AC-13 is not accepted")
        dispatch.check(all(nodes[k]["kind"] == "review" and nodes[k]["deps"] == [node_id]
                           and nodes[k]["detail"]["execution_card"] == node_id and states[k]["status"] == "READY"
                           for k in review_nodes), "Every selected AC-13 witness node must be ready")
    else:
        dispatch.check(states[node_id]["status"] == "READY", "Task is not ready: " + node_id)
    rec = records[permit]
    target = read(rec["evidence"]["subject"])
    authority = read(rec["evidence"]["authority"])
    obj, = authority["object_manifest"]
    dispatch.check(states[permit]["status"] == "ACCEPTED" and authority["decision"] == "APPROVED"
                   and authority["node_id"] == permit and target["node_id"] == permit and target["dag_sha256"] == dag
                   and target["binding"] == registry["binding"]
                   and obj["version"] == "sha256:" + rec["evidence"]["subject"]["sha256"]
                   and api["timestamp"](obj["window_start"]) <= now < api["timestamp"](obj["window_end"]),
                   "An active grant for this exact subject is required")
    for key, pin in target["product_subjects"].items():
        dispatch.check(states[key]["status"] == "ACCEPTED" and records[key]["subject_sha256"] == pin,
                       "Changed product subject: " + key)
    integrated = target.get("integration_build")
    dispatch.check((build is None) == (integrated is None), "Test driver and permitted build do not match")
    if integrated:
        from f4_integrations import BUILDS, PROTOCOLS, verify, verify_protocol
        from f4_repairs import approved_item
        release_ref = integrated["receipt_sha256"]
        dispatch.check(len(release_ref) == 64 and all(c in "0123456789abcdef" for c in release_ref),
                       "Invalid build registration reference")
        raw = (BUILDS / (release_ref + ".json")).read_bytes()
        dispatch.check(dispatch.sha(raw)==release_ref, "Changed build registration")
        registration=json.loads(raw)
        dispatch.check(all(integrated.get(k)==v for k,v in registration.items()),
                       "Changed permitted build")
        item=approved_item(registration["node_id"],receipt=registration["authority_sha256"],target=registration["approved_target_sha256"])
        verify(registration,item)
        protocol=integrated.get("retest_protocol") or {}
        digest=protocol.get("receipt_sha256","")
        dispatch.check(len(digest)==64 and all(c in "0123456789abcdef" for c in digest),"Missing protocol registration")
        original=(PROTOCOLS/(digest+".json")).read_bytes()
        dispatch.check(dispatch.sha(original)==digest and dict(json.loads(original),receipt_sha256=digest)==protocol,
                       "Changed test protocol registration")
        dispatch.check(protocol["node_id"]==node_id,"The protocol does not cover this test")
        verify_protocol(protocol,dict(registration,receipt_sha256=release_ref))
        expected = ROOT / registration["manifest"]["path"]
        dispatch.check(Path(build).resolve()==expected.resolve() and
                       dispatch.sha(expected.read_bytes())==registration["manifest"]["sha256"], "Incorrect build manifest")
    result = dict(node_id=node_id, checked_at=now.isoformat(), registry=pointer["registry"], binding=target["binding"],
                permit=permit, target_sha256=rec["subject_sha256"], authority=rec["evidence"]["authority"],
                window=[obj["window_start"], obj["window_end"]], product_subjects=target["product_subjects"],
                upstream_receipts=states[node_id]["upstream_receipts"])
    if integrated:
        result["integration_build"] = integrated
    if review_nodes:
        parent = records[node_id]
        subject = parent["evidence"]["subject"]
        original = read(subject)
        dispatch.check(subject["sha256"] == parent["subject_sha256"] and original["node_id"] == node_id and
                       sorted(original["original_cases"]) == sorted(nodes[k]["detail"]["id"] for k in all_witnesses),
                       "AC-13 original does not cover the signed independent cases")
        for path,digest in original["components"].items():
            member = (ROOT/path).resolve()
            dispatch.check(member.is_relative_to(ROOT) and dispatch.sha(member.read_bytes()) == digest,
                           "Changed AC-13 replay component: " + path)
        result["independent_review"] = dict(nodes=review_nodes, accepted_subject=subject,
                                            upstream_receipts={k:states[k]["upstream_receipts"] for k in review_nodes})
    return result


def finish(node_id, binding):
    ref=binding.get("integration_build",{}).get("manifest")
    selected=binding.get("independent_review",{}).get("nodes",[])
    live = start(node_id, build=(ROOT / ref["path"]) if ref else None,
                 witness_node=selected[0] if len(selected)==1 else None)
    for key in live.keys() - {"registry", "checked_at"}:
        dispatch.check(live[key] == binding[key], "Test binding changed: " + key)
    return live
