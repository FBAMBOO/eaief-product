"""Read the signed F4 test-permit definitions and the current case's verified dispatch states."""
from datetime import datetime, timezone
from pathlib import Path

from dispatch import load_release
from incremental_decisions import DISPATCH, fingerprint, read_reference
from check_confirmation import decode
from f4_candidates import bind_candidate


MATERIAL_FIELDS = ("status", "target_mode", "environment", "tenant", "site", "source", "account_ref", "adapter",
                   "version", "subject_sha256", "oracle_ref", "operation", "authority_role", "authority_ref",
                   "window_start", "window_end", "evidence_ref", "needed")
MATERIAL_STATUSES = ("PARTIAL", "REFERENCES_AVAILABLE", "PENDING")
TARGET_MODES = ("ISOLATED", "ENTERPRISE")
CATEGORIES = {"T":"Matrix, End-to-end scene and review", "A":"Examples of system acceptances", "B":"Assessment missions", "F":"Functional acceptance", "H":"enterprise reserve set"}


def build_f4_catalog(root: Path, dag_sha256: str, *, registry_ref=None, at=None):
    plan = root.parent / "EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip"
    release = root.parent / "EAIEF_F2_E3_zh.zip"
    api, nodes, order, pin, cards, _ = load_release(plan, release)
    if pin != dag_sha256:
        raise ValueError("F4 Permit definition inconsistent with signed taskchart")
    folder = root / DISPATCH
    pointer = decode((folder / "current.json").read_bytes())
    ref=registry_ref or pointer["registry"]
    registry = read_reference(folder, ref, r"progress-[a-f0-9]{64}\.json")
    if registry["binding"] != pointer["binding"] or registry["dag_sha256"] != pin:
        raise ValueError("F4 Permit status inconsistent with development or mission chart")
    now=at or datetime.now(timezone.utc)
    states = api["evaluate"](nodes, order, registry["records"], registry["binding"], folder, now)
    from f4_integrations import available, bind
    builds=available(root,now,receipt_history=True)
    if any(v["status"]=="INVALID_EVIDENCE" for v in states.values()):
        raise ValueError("F4 Build originals with references to unverified")
    definitions, items = [], []
    for node in nodes.values():
        if node["kind"] != "signature" or node["level"] != "F4_TEST_PERMISSION":
            continue
        detail = node["detail"]
        card = cards[detail["card"]]
        scope = card["scope_requirements"]
        if scope["exact_operation"] != detail["operation"] or scope["additional_subject_id"] != node["scope_id"]:
            raise ValueError("F4 Object does not match the fixed taskcard" + node["id"])
        row = dict(node_id=node["id"], scope_id=node["scope_id"], title=card["title"], operation=detail["operation"],
                   required_role=node["role"], independent_role=card["review"]["reviewer"],
                   independent_check=card["review"]["independent_check"], predicates=detail["predicates"],
                   dependencies=node["deps"], enterprise_dependencies=[k for k in node["deps"] if k.startswith("ENTRY-I-")],
                   reference=node["reference"], card_id=card["id"], category=CATEGORIES[card["id"].split("-")[1][0]],
                   evidence_required=card["review"]["evidence"], inputs=card["inputs"])
        definitions.append(row)
        state = states[node["id"]]
        item=dict(row, definition_sha256=fingerprint(row), status=state["status"], waiting_on=state["missing"])
        item["permit_offer"]=bind_candidate(item,card,nodes,states,registry,pin)
        if card["id"] in builds:
            release=builds[card["id"]]
            bind(item["permit_offer"],release,states,registry)
            if "retest_protocol" in release:
                from repair_intake import checked_file
                protocol=decode(checked_file(release["retest_protocol"]["protocol"],root/"integrations"))
                limits=protocol.get("missing_measurements",protocol.get("limits",[]))
                item["retest_limits"]=[limits] if isinstance(limits,str) else limits
        if state["status"] == "ACCEPTED":
            ref = registry["records"][node["id"]]["evidence"]["authority"]
            grant = read_reference(folder, ref, r"permit-registrations/[a-f0-9]{64}/S-SCOPE-W12-[A-Z]\d{2}-authority\.json")
            obj, = grant["object_manifest"]
            item["registered_permit"] = dict(window_start=obj["window_start"], window_end=obj["window_end"],
                                             target_sha256=grant["subject_sha256"], receipt=ref["sha256"])
        if state["status"] == "ACCEPTED":
            tested = states[card["id"]]
            item["test_state"] = dict(status=tested["status"], reason=tested["reason"], waiting_on=tested["missing"])
        items.append(item)
    return dict(dag_sha256=pin, packet_sha256=fingerprint(dict(dag_sha256=pin, definitions=definitions)),
                registry_sha256=(registry_ref or pointer["registry"])["sha256"], items=items)
