"""Run the three original AC-12 business approval cases against the registered W09 build."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
PRODUCT=HERE.parent/"W12-T09"
BUILD=PRODUCT/"build-003/manifest.json"
NODE="W12-A12"


def digest(p):return sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_bytes())
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
def pin(x):return sha256(rfc8785.dumps(x)).hexdigest()

REQUIRED={
    "P":{"unsigned source action","altered scope is refused","changed parameter has no matching independent validation",
         "expired signed native approval denied at the source","source version change invalidates actual outstanding approval",
         "source response alone does not upgrade state","independent readback promotes to verified"},
    "N":{"the native current order rejects a separately signed request for a different business identifier",
         "distinct signer-approved order did not change the registered native order","changed parameter cannot consume original approval",
         "changed environment cannot consume original approval","real source epoch changed following approval",
         "no-effect transport receipt cannot become verified","indeterminate duplicate does not dispatch",
         "new connection independently reconciles the receipt","exact duplicate reads original"},
    "R":{"same key after denied request only reopens recorded result","same successful request returns its historical status",
         "revision after owner's sign-off does not submit old request","one original success after all exact replays"}}


def same(a,b):
    if rfc8785.dumps(a)!=rfc8785.dumps(b):
        raise ValueError("Original AC-12 values or signed source evidence disagree")


def verified_effect(witness,item):
    q=item["request"];signed=item["native_approval"]["body"]
    row,=witness["receipts"]
    same([witness["role"],witness["read_only"],witness["target"],row,witness["state"]],
         ["m11_observe","on",q["target"],[q["intent"],q["operation"],pin(q),pin(signed),0,q["value"],q["revision"]+1],
          [q["value"],q["revision"]+1,q["epoch"],q["fence"]]])


def journal_status(journal,q,state):
    row,=(r for r in journal["jobs"] if r[:2]==[q["tenant"],q["intent"]])
    same(row,[q["tenant"],q["intent"],pin(q),state,q["actor"]])
    phases=[r[2] for r in journal["phases"] if r[:2]==row[:2]]
    same(phases[-1],state)
    return phases


def compare(oracle,raw):
    cases=read(raw/"cases.json"); sources=read(raw/"isolation.json"); checks=read(raw/"checks.json")
    ids=[c["id"] for c in oracle]
    if set(ids)!=set(cases) or set(ids)!=set(sources) or len({s["source_system_id"] for s in sources.values()})!=3:
        raise ValueError("Expected three independent original business cases")
    report=[]
    for spec in oracle:
        key=spec["id"]; source=sources[key]; controls=[c for c in checks if c["case"]==key]
        if (not REQUIRED[key[-1]]<={c["test"] for c in controls} or
                any(rfc8785.dumps(c["actual"])!=rfc8785.dumps(c["expected"]) for c in controls)):
            raise ValueError("Missing or differing observations for "+key)
        for name, item in source["business_contracts"].items():
            action=item["action"]; req=item["request"]; signed=item["native_approval"]
            effect=action["expected_effect"]; scope=action["scope"]
            target=action["target_ref"]
            contract=[target["tenant"],target["id"],target["revision"],scope["purpose"],scope["environment"],
                      scope["resource_ids"],effect["operation"],effect["target"],effect["actor"],effect["epoch"],effect["fence"],
                      action["parameters"]["quantity"],effect["after_value"],effect["before_revision"],effect["after_revision"]]
            request=[req["tenant"],req["target"],req["revision"],req["purpose"],req["environment"],[req["target"]],
                     req["operation"],req["target"],req["actor"],req["epoch"],req["fence"],req["value"],req["value"],
                     req["revision"],req["revision"]+1]
            if (rfc8785.dumps(action)!=rfc8785.dumps(item["source_action"])
                    or rfc8785.dumps(contract)!=rfc8785.dumps(request)
                    or not pin(action)==item["source_plan_sha256"]==req["plan_sha256"]
                    or not name==action["idempotency_key"]==req["intent"] or pin(req)!=signed["body"]["request_sha256"]
                    or pin(item["validation"])!=signed["body"]["validator_sha256"]):
                raise ValueError("Native owner, validation and current signed request must concern the same order")
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(item["native_public_key"])).verify(
                bytes.fromhex(signed["signature"]),rfc8785.dumps(signed["body"]))
            original,grant=item["draft_request"],item["draft_approval"]
            draft=item["draft"]
            same([original["operation"],draft["digest"],pin(grant),grant["request"],original["params"],original["target"],draft["plan"]["target_ref"]],
                 [effect["draft_sha256"],effect["draft_sha256"],effect["draft_approval_sha256"],pin(original),action["parameters"],req["target"],target])
            messages=dict(requester=original,approver=grant,executor=dict(request=pin(original),approval=pin(grant)))
            for role,message in messages.items():
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(item["draft_public_keys"][role])).verify(
                    bytes.fromhex(item["draft_signatures"][role]),rfc8785.dumps(message))
        raw_case=cases[key]; contracts=source["business_contracts"]
        item=contracts["approved-effect"]
        if key=="T-AC12-P":
            same([raw_case["request"],raw_case["proof"],raw_case["validation"]],
                 [item["request"],item["native_approval"],item["validation"]])
            verified_effect(raw_case["after"],item)
            same([raw_case["before"]["receipts"],raw_case["before"]["state"][:2],raw_case["status"]["state"]],[[],[0,7],"verified"])
            for name,rev in (("p-expired-approval",7),("p-prior-version",8)):
                rejected=raw_case["denied_sources"][name]
                same([rejected["target"],rejected["state"][:2],rejected["receipts"]],[contracts[name]["request"]["target"],[0,rev],[]])
        if key=="T-AC12-N":
            other=cases[key]["distinct_signed_request"]; second=cases[key]["distinct_approval"]
            item=source["business_contracts"]["approved-effect"]
            if other["intent"]==item["action"]["idempotency_key"] or second["body"]["request_sha256"]!=pin(other):
                raise ValueError("Distinct native order observation missing")
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(item["native_public_key"])).verify(
                bytes.fromhex(second["signature"]),rfc8785.dumps(second["body"]))
            same(raw_case["scope_checks_initial"],raw_case["distinct_readback"])
            same([raw_case["distinct_status"],raw_case["distinct_readback"]["receipts"],raw_case["distinct_readback"]["target"],
                  raw_case["epoch"]["receipts"],raw_case["expired"]["receipts"]],["denied",[],other["target"],[],[]])
            journal_status(raw_case["journal"],other,"denied")
            branches=raw_case["negative"]
            same([branches["transport_200_without_effect"]["http_status"],branches["transport_200_without_effect"]["source"]["receipts"],
                  branches["approval_replay"]["repeat"],branches["TOCTOU"]["state"]],[200,[],"verified","denied"])
            recovery=raw_case["unknown_reconciliation"]; passed=contracts["timeout-T-AC12-N"]
            same(recovery["request"],passed["request"])
            same(recovery["before_readback"],recovery["after_readback"])
            verified_effect(recovery["after_readback"],passed)
            phases=journal_status(recovery["journal"],passed["request"],"verified")
            same("unknown_effect" in phases,True)
        if key=="T-AC12-R":
            prior=contracts["immutable-key"]["request"]; declined=raw_case["revised"]
            same([declined["target"],declined["receipts"],declined["state"][:2]],[prior["target"],[],[0,prior["revision"]+1]])
            verified_effect(raw_case["successful"],item)
            journal_status(raw_case["journal"],prior,"denied")
            journal_status(raw_case["journal"],item["request"],"verified")
        report.append(dict(id=key,original_assertions=spec["assertions"],source_system_id=source["source_system_id"],
                           original_controls=len(controls),same_subject_contracts=len(source["business_contracts"]),
                           evidence=["scenario/cases.json#"+key,"scenario/checks.json#"+key,"scenario/isolation.json#"+key]))
    return report


def main(inputs,pg,out):
    sys.path[:0]=[str(ROOT/"tests/system"),str(PRODUCT)]
    from permit_guard import start, finish
    from runtime import load_product
    grant=start(NODE,build=BUILD)
    if grant["node_id"]!=NODE or inputs!=(ROOT/".runtime/verified").resolve():
        raise ValueError("Expected the grant and verified inputs for AC-12")
    protocol=HERE/"retest-protocol.json"
    registered=grant["integration_build"]["retest_protocol"]["protocol"]
    if (ROOT/registered["path"]).resolve()!=protocol or digest(protocol)!=registered["sha256"]:
        raise ValueError("Not the registered AC-12 protocol")
    obj=read(protocol)
    if (obj["node_id"]!=NODE or digest(BUILD)!=obj["manifest_sha256"]
            or (ROOT/obj["driver_path"]).resolve()!=Path(__file__).resolve() or digest(Path(__file__))!=obj["driver_sha256"]):
        raise ValueError("AC-12 protocol or build mismatch")
    for name,h in (obj["support"]|obj["frozen_inputs"]).items():
        p=(ROOT/name).resolve()
        if not p.is_relative_to(ROOT) or digest(p)!=h:raise ValueError("Protocol input changed: "+name)
    cards=read(inputs/"plan/tasks/session_cards.json")["tasks"]
    card,=(c for c in cards if c["id"]==NODE)
    out.mkdir(parents=True,exist_ok=False)
    save(out/"expected.json",dict(binding=grant,oracle=card["system_cases"],acceptance=card["acceptance_baseline"]))
    with load_product(BUILD) as tree:
        public=tree/"tests/system/acceptance"
        suite=public/"AC-12/run.py"
        suite.parent.mkdir(parents=True)
        suite.write_bytes((HERE/"case_driver.py").read_bytes())
        (public/"action_cases.py").write_bytes((HERE/"action_support.py").read_bytes())
        driver=runpy.run_path(str(suite),run_name="bound_ac12_cases")
        driver["run"](inputs,pg,out/"scenario",grant)
    results=compare(card["system_cases"],out/"scenario")
    save(out/"comparison.json",results)
    save(out/"finish.json",finish(NODE,grant))
    save(out/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/core",product_node="W12-T09",
        built_sha256=digest(BUILD),protocol_sha256=digest(protocol),original_cases=[r["id"] for r in results],
        scope="Isolated synthetic orders, separately scoped AC-12 grant, awaiting independent review.",
        raw={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file()}))


if __name__=="__main__":
    if len(sys.argv)!=4:raise SystemExit("retest.py <verified inputs> <isolated PostgreSQL bin> <new evidence directory>")
    main(*(Path(v).resolve() for v in sys.argv[1:]))
