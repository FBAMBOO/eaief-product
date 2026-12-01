"""Read one authorized CASE-05 run and compare its raw observations with the signed scenario."""
from hashlib import sha256
from pathlib import Path
import json
import sqlite3
import sys
import rfc8785

ROOT = Path(__file__).resolve().parents[4]
def read(path):
    return json.loads(path.read_bytes())


def verify(folder):
    expected=read(folder/"expected.json")
    permit=expected["binding"]
    end=read(folder/"finish.json")
    raw=folder/"scenario"
    trace=read(raw/"trace.json")
    by_name={s["step"]:s["observed"] for s in trace}
    spec=next(t["case_spec"] for t in read(ROOT/".runtime/verified/plan/tasks/session_cards.json")["tasks"] if t["id"]=="W12-T09")
    assert [s["step"] for s in trace]==[s["run_id"] for s in spec["steps"]]
    steps=[by_name[s["run_id"]] for s in spec["steps"]]
    task,envelope,typed,profile,gaps,before,selection,info,aligned,claim,gate,context,projection,plan,compiled,after,unknown,updated,validation,final,feedback=steps
    sig=lambda obj:sha256(rfc8785.dumps(obj)).hexdigest()
    action=plan["execution_action"]
    q=compiled["request"]
    receipt,=after["receipts"]
    effect=action["expected_effect"]
    branches=read(raw/"negative.json")
    checks={}
    def check(name,fact):
        if not fact: raise AssertionError(name)
        checks[name]=True
    check("prompt matches immutable intake",sha256(envelope["prompt"].encode()).hexdigest()==task["prompt_digest"])
    check("operator and tenant",envelope["actor"]==q["actor"]=="operator" and envelope["tenant"]==q["tenant"]=="site_east")
    check("typed task capability",typed["task"]["task_id"]==task["id"]=="CASE-05" and typed["caps"]==typed["task"]["capabilities"]==["CAP-05"])
    check("requirements match source effect",profile["target"]==q["target"]=="W-100" and profile["parameters"]=={"quantity":7} and profile["postcondition"]=={"value":7,"revision":8})
    check("initial hard gap recorded",any(x["resolution"]=="block_and_record_gap" for x in gaps) and gaps==gate["before"]["gaps"])
    check("native order baseline",before["role"]=="m11_observe" and before["read_only"]=="on" and before["state"]==[0,7,1,1] and not before["receipts"])
    check("bounded selection and pinned snapshot",selection["budget"]["rows"]>0 and any(i["decision"]=="pinned" for i in selection["selection"]) and selection["vector"])
    source=json.loads(info["text"])
    check("source item matches native input",source["source_state"]==before["state"] and source["target"]==before["target"]==profile["target"])
    check("aligned source and evidence digest",aligned["source"]==info["source_ref"] and aligned["evidence"]==info["evidence_ref"] and aligned["root"]==info["root"]=="sha256:"+sig(source))
    check("deterministic before-state",claim==dict(current_value=0,revision=7,historical_receipts=[]))
    check("stage-specific sufficiency",gate["before"]["decision"]=="Blocked" and gate["after"]["decision"]=="Ready")
    check("pinned pre-effect context",context["context"]["task_id"]==task["id"] and context["context"]["snapshot_vector"]==selection["vector"] and context["known_gap"])
    check("observable projection and four tools",projection["prompt"] and len(projection["tools"])==4 and projection["model_calls"]==0)
    check("adopted exact typed action",q["plan_sha256"]==plan["source_enrolled_sha256"]==sig(action) and action["idempotency_key"]==q["intent"] and action["parameters"]["quantity"]==effect["after_value"]==q["value"])
    check("approval bound to actual request",compiled["approval"]["request_sha256"]==sig(q) and receipt[2:4]==[sig(q),sig(compiled["approval"])] and action["scope"]["purpose"]==q["purpose"])
    check("source owner, tenant, target, environment and version match",action["target_ref"]["id"]==effect["target"]==q["target"] and action["target_ref"]["tenant"]==q["tenant"] and action["environment"]==q["environment"]=="SIM" and effect["actor"]==q["actor"] and action["target_ref"]["revision"]==effect["before_revision"]==q["revision"])
    check("distinct planner draft and source adoption",effect["draft_sha256"]==plan["draft"]["digest"] and effect["draft_approval_sha256"]==plan["approval_sha256"])
    check("one native effect from zero to seven",after["role"]=="m11_observe" and after["read_only"]=="on" and after["state"]==[7,8,1,1] and receipt[:2]==[q["intent"],"set_quantity"] and receipt[4:]==[0,7,8])
    check("unknown after lost reply",unknown["state"]=="unknown_effect" and unknown["intent"]==q["intent"])
    check("context revised from same task",updated["prior"]==context["reference"] and updated["reference"]["id"]==context["reference"]["id"] and updated["reference"]["revision"]>updated["prior"]["revision"] and updated["source"]["source_state"]==after["state"])
    check("independent validation links native state",validation["source"]==after and validation["validation"]==compiled["validation"] and validation["negative"]==branches)
    check("restored once and verified",final["state"]=="verified" and [r["phase"] for r in final["history"]]==["intent_recorded","in_flight","unknown_effect","completed","verified"])
    check("feedback retained as candidate",fb:=json.loads(feedback["body"]))
    check("feedback references effect",fb["source"]==q["intent"] and fb["reply_lost"] and fb["state"]=="verified" and feedback["can_consume"] is False and feedback["content_digest"]=="sha256:"+sha256(feedback["body"].encode()).hexdigest())
    check("idempotent repeat and stale version",branches["approval_replay"]=={"repeat":"verified","mismatched_version":"denied"} and branches["TOCTOU"]["state"]=="denied")
    ack=branches["transport_200_without_effect"]
    check("transport ACK separate from effect",ack["http_status"]==200 and not ack["source"]["receipts"])
    check("separate compensation approval",branches["compensation_failed"]["state"]=="compensation_failed")
    with sqlite3.connect((raw/"broker-readback.sqlite").resolve().as_uri()+"?mode=ro",uri=True) as db:
        stored=db.execute("SELECT request, source_pin, state FROM jobs WHERE tenant=? AND intent=?",(q["tenant"],q["intent"])).fetchall()
        check("durable broker request bytes and digest",len(stored)==1 and json.loads(stored[0][0])==q and stored[0][1:]==(sig(q),"verified"))
        phases=[r[0] for r in db.execute("SELECT phase FROM phases WHERE tenant=? AND intent=? ORDER BY rowid",(q["tenant"],q["intent"]))]
        check("durable phase history agrees",phases==[r["phase"] for r in final["history"]])
    control=read(folder/"contract-controls/sources.json")
    check("separate scoped order one native mutation",control["before"]["effects"]==[] and control["after"]["effects"]==[["scoped-set","set_quantity",0,5,2]] and control["adoption"]==control["before"]["plan"]==control["after"]["plan"])
    check("scenario and engineering assertions",all(r["passed"] for r in read(raw/"checks.json")+read(folder/"contract-controls/checks.json")))
    check("exact permit throughout",permit["target_sha256"]==end["target_sha256"]=="8ba904020b9a48b3d4d8cfaf835a25bd723bd730936a1d0b55f7369950c3b84c" and permit["integration_build"]==end["integration_build"])
    return dict(assertions=checks,steps=len(steps),source_quantity=after["state"][0],revision=after["state"][1],effects=len(after["receipts"]),final_state=final["state"])


if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1])),ensure_ascii=False))
