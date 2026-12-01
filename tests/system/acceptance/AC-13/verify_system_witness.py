"""Reconcile the SYS-T-AC13 witnesses with signed oracles, native receipts and a second AC run."""
import json
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[4]


def read(file):
    return json.loads(file.read_bytes())


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def pin(value):
    return sha256(rfc8785.dumps(value)).hexdigest()


def case_result(kind, actual):
    if kind == "P":
        return (actual["before_commit"]["source"]["receipts"],
                [r["phase"] for r in actual["committed_timeout"]["status"]["history"]],
                len(actual["after_commit"]["source"]["receipts"]), actual["workflow"]["steps"][0]["state"],
                actual["withdrawn_source"]["state"][:2])
    if kind == "N":
        return (actual["workflow"]["steps"][0]["state"], actual["compensation"]["state"],
                len(actual["source"]["receipts"]), actual["source"]["state"][:2])
    return (actual["reconciled_before_withdrawal"], len(actual["source_after_withdrawal"]["receipts"]),
            actual["source_after_withdrawal"]["state"][:2])


def verify():
    dag = read(ROOT/".runtime/verified/plan/dispatch/dag.json")
    nodes = {item["id"]:item for item in dag["nodes"]}
    parent = ROOT/"evidence/W12-A13"
    separate = read(parent/"independent-root-002/replay/cases.json")
    source = parent/"system-platform-002/replay"
    sources = set()
    reviewed = []
    for kind in "PNR":
        case = "T-AC13-" + kind
        node = "SYS-" + case
        folder = ROOT/"evidence"/node/"independent-platform-002"
        subject = folder/"manifest.json"
        report, data, trial, guard = map(read, (subject, folder/"witness.json", folder/"original-replay.json",folder/"guards.json"))
        checks = {}
        def require(label, condition):
            if not condition:
                raise ValueError(node + " " + label)
            checks[label] = True
        require("raw SHA-256 and frozen case oracle", all(digest(folder/file)==value for file,value in report["raw"].items())
                and read(folder/"oracle.json")==nodes[node]["detail"] and report["node_id"]==node)
        require("approved parent and both test window observations", all(
            g["independent_review"]["accepted_subject"]["sha256"]==digest(parent/"formal-002/manifest.json")==report["parent_subject_sha256"]
            and node in g["independent_review"]["nodes"] and g["target_sha256"]==report["permit_sha256"] and
            datetime.fromisoformat(g["window"][0])<=datetime.fromisoformat(g["checked_at"])<datetime.fromisoformat(g["window"][1])
            for g in (guard["start"],guard["finish"])))
        require("original case raw from sealed fresh replay", trial["source_manifest"]==digest(source/"manifest.json")
                and trial["actual"]==read(source/"cases.json")[case] and trial["isolation"]==read(source/"isolation.json")[case])
        oracle = {"P":([],["intent_recorded","in_flight","unknown_effect","completed","verified"],1,"cancelled",[7,8]),
                  "N":("reconciling","compensation_failed",1,[7,8]), "R":("verified",1,[7,8])}[kind]
        require("original business outcomes and separate root replay",
                case_result(kind,trial["actual"])==oracle==case_result(kind,separate[case]))
        all_checks = [*read(folder/"checks.json"),*trial["checks"]]
        require("all recorded observations equal expected", all(rfc8785.dumps(v["actual"])==rfc8785.dumps(v["expected"]) for v in all_checks))
        opened = {data["postgres_system_id"],trial["isolation"]["source_system_id"]}
        require("separate PostgreSQL system identifiers", len(opened)==2 and not sources.intersection(opened))
        sources.update(opened)
        contract = data["contract"]
        req, approval = contract["request"],contract["native_approval"]
        statements = {"requester":contract["draft_request"], "approver":contract["draft_approval"],
                      "executor":{"request":pin(contract["draft_request"]), "approval":pin(contract["draft_approval"])}}
        for role, statement in statements.items():
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(contract["draft_public_keys"][role])).verify(
                bytes.fromhex(contract["draft_signatures"][role]),rfc8785.dumps(statement))
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(contract["native_public_key"])).verify(
            bytes.fromhex(approval["signature"]),rfc8785.dumps(approval["body"]))
        require("three draft signers, native approval, request and validation pins", approval["body"]["request_sha256"]==pin(req)
                and approval["body"]["validator_sha256"]==pin(contract["validation"]))
        before, effect, after = (data[k] for k in ("before","at_exit","after"))
        require("independent native observers", all((r["role"],r["read_only"])==("m11_observe","on") for r in (before,effect,after))
                and len({r["pid"] for r in (before,effect,after)})==3)
        require("initial source and typed action",before["state"][:7]==[req["tenant"],req["target"],0,7,1,1,True]
                and before["state"][7]==pin(contract["action"])==req["plan_sha256"] and not before["receipts"])
        post = kind!="P"
        receipts = [[req["tenant"],req["intent"],req["target"],req["operation"],req["actor"],pin(req),pin(approval["body"]),0,7,8]] if post else []
        require("native cut and exact original effect",data["crash"]["exit_code"]!=0 and data["crash"]["port_calls"][-1]=="submit"
                and effect["receipts"]==after["receipts"]==receipts and after["state"][2:4]==effect["state"][2:4]==([7,8] if post else [0,7]))
        require("durable phases and user-visible recovery",after["state"][6]==(kind!="R") and
                [r[1] for r in data["phases"] if r[0]==req["intent"]]==(["intent_recorded","in_flight"]+(["completed","verified"] if post else []))
                and data["workflow"]["steps"][0]["state"]=={"P":"cancelled","N":"reconciling","R":"ready"}[kind])
        reviewed.append(dict(node_id=node,subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=digest(subject),
                             producer_id=report["producer_id"],reviewer_id="Codex /root",status="ACCEPTED",
                             scope="Frozen AC-13 "+kind+" internal isolated system case",result_detail=checks,
                             original_assertions=len(trial["checks"]),additional_assertions=len(read(folder/"checks.json")),
                             comparison_sha256=digest(parent/"independent-root-002/replay/cases.json")))
    return reviewed


if __name__=="__main__":
    for review in verify():
        if sys.argv[1:]==["--record"]:
            folder=ROOT/"evidence"/review["node_id"]/"independent-root-001"
            folder.mkdir(exist_ok=True)
            review["reviewed_at"]=datetime.now(timezone.utc).isoformat()
            with (folder/"review.json").open("x",encoding="utf8",newline="\n") as stream:
                stream.write(json.dumps(review,indent=2,ensure_ascii=False)+"\n")
        print(review["node_id"],review["status"],review["subject_sha256"])
