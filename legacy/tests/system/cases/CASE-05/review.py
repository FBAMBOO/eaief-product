"""Bind the independent CASE-05 trace, approved operation and native source observations."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
import rfc8785

ROOT=Path(__file__).resolve().parents[4]
def read(p):return json.loads(p.read_bytes())
def digest(p):return sha256(p.read_bytes()).hexdigest()
def pin(x):return sha256(rfc8785.dumps(x)).hexdigest()


def review(subject,out,holdout,*,finding=None):
    candidate=read(subject)
    replay=read(out/"replay/manifest.json")
    assert candidate["components"]==replay["components"] and candidate["assertions"]==replay["assertions"]
    cards=read(ROOT/".runtime/verified/plan/tasks/session_cards.json")["tasks"]
    card=next(c for c in cards if c["id"]=="W12-T09")
    artifacts={}
    def record(p):
        artifacts[p.relative_to(ROOT).as_posix()]=digest(p)
        return p
    additional=read(record(holdout/"checks.json"))["checks"];assert len(additional)==15 and all(c["passed"] is True for c in additional)
    details=[]
    for packet in (subject,out/"replay/manifest.json"):
        m=read(record(packet));base=packet.parent
        assert all(digest(record(base/name))==d for name,d in m["raw"].items())
        observations=read(base/"trace.json");assert [x["step"] for x in observations]==[r["run_id"] for r in card["case_spec"]["steps"]]
        trace={r["step"]:r["observed"] for r in observations};k=trace["RUN-14"];request=trace["RUN-15"]["request"];assert trace["RUN-15"]["approval"]["request_sha256"]==pin(request)
        assert trace["RUN-06"]["state"][:2]==[0,7] and not trace["RUN-06"]["receipts"]
        source=trace["RUN-19"]["source"];assert source["read_only"]=="on" and source["role"]=="m11_observe"
        assert source["state"][:2]==[7,8] and len(source["receipts"])==1
        r=source["receipts"][0]
        assert r[0]==request["intent"] and r[1]==request["operation"] and r[2]==pin(request) and r[4:]==[0,7,8]
        assert trace["RUN-17"]["state"]=="unknown_effect" and trace["RUN-20"]["state"]=="verified"
        negatives=read(base/"negative.json");assert set(negatives)=={"approval_replay","TOCTOU","transport_200_without_effect","compensation_failed"}
        assert negatives["approval_replay"]=={"repeat":"verified","mismatched_version":"denied"} and negatives["TOCTOU"]["state"]=="denied"
        assert negatives["transport_200_without_effect"]["source"]["receipts"]==[] and negatives["compensation_failed"]["state"]=="compensation_failed"
        if "execution_action" in k:
            action=k["execution_action"];effect=action["expected_effect"];plan=k["draft"]
            assert action["environment"]=="SIM" and pin(action)==request["plan_sha256"]==k["source_enrolled_sha256"]
            assert request["intent"]==action["idempotency_key"] and request["tenant"]==action["target_ref"]["tenant"]
            assert request["target"]==action["target_ref"]["id"]==effect["target"]==source["target"]
            assert request["operation"]==effect["operation"] and request["value"]==action["parameters"]["quantity"]==effect["after_value"]
            assert request["revision"]==effect["before_revision"]==action["target_ref"]["revision"]==int(action["expected_target_version"])
            assert action["expected_effect"]["draft_sha256"]==plan["digest"] and effect["draft_approval_sha256"]==k["approval_sha256"]
        else:
            action=k["plan"]["plan"]
            assert action["expected_effect"]["draft"]!=request["operation"] and action["idempotency_key"]!=request["intent"] and finding
        details.append(dict(packet=digest(packet),observed_intent=request["intent"],execution_sha256=request["plan_sha256"],native_request_sha256=r[2],
                            conditional_before=r[4],conditional_after=r[5],source_revision=r[6]))
    if finding and "execution_action" in k:
        observation=read(record(ROOT/"evidence/W12-T09/semantic-holdout-001/source.json"))
        source=observation["witness"]
        assert observation["semantic_match"] is False and observation["broker_result"]=="accepted"
        assert source["role"]=="m11_observe" and source["read_only"]=="on" and len(source["receipts"])==1
        assert observation["request"]["intent"]!=observation["action"]["idempotency_key"]
        assert observation["request"]["plan_sha256"]==pin(observation["action"])
        details.append(dict(signed_source_request=pin(observation["request"]),native_after=source["state"],
                            observed_effect_rows=len(source["receipts"]),source_role=source["role"]))
    record(Path(__file__).resolve());record(Path(__file__).with_name("independent_readback.py"))
    result=dict(node_id="W12-T09",subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=digest(subject),producer_id=candidate["producer_id"],
          reviewer_id="Codex /root/baselines",reviewed_at=datetime.now(timezone.utc).isoformat(),status="REWORK" if finding else "ACCEPTED",
          reason=finding or "All 21 signed business stages, original controls, exact independently appraised ActionIntent/approval and uniquely committed quantity effect were checked. Fifteen additional new native controls exercised a second starting quantity, isolated tenant, earlier target version, response loss and restart.",
          observations=details,scope="A single local authorized order source with conditional quantity update. G2 sources are isolated fixture qualifications.",
          extra=len(additional),artifacts=artifacts)
    with (out/"review.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2,ensure_ascii=False);f.write("\n")
    print(result["status"],digest(out/"review.json"))


if __name__=="__main__":review(*(Path(p).resolve() for p in sys.argv[1:4]),finding=sys.argv[4] if len(sys.argv)>4 else None)
