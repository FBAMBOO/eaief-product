"""Verify source-read approvals against the build's pure contract predicate. Opens no business connection."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import ast
import json
import sys

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent / "W12-T09"
BUILD = PRODUCT / "build-003/manifest.json"


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def canonical_pin(value):
    return digest(rfc8785.dumps(value))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def signature(pub, sig, message):
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(bytes.fromhex(sig),rfc8785.dumps(message))


def inspect_source():
    # These are the reviewed bytes where the source holds the target lock, compares the
    # chosen plan and request, and returns a denial before delegating to the native writer.
    manifest = read(BUILD)
    require(digest(BUILD.read_bytes())=="57234239ffa0822e8c16c3cba01b18f25b30d770f172bd0f3916fa1e12dab8a5","Unexpected product")
    archive = BUILD.parent / manifest["artifact"]["path"]
    require(digest(archive.read_bytes())==manifest["artifact"]["sha256"],"Archive differs")
    with ZipFile(archive) as package:
        name="eaief/execution/_contract.py"
        module=package.read(name)
        require(digest(module)==manifest["artifact"]["members"][name],"Contract module differs")
    tree=ast.parse(module)
    predicate,=(f for f in tree.body if isinstance(f,ast.FunctionDef) and f.name=="matches")
    cls,=(f for f in tree.body if isinstance(f,ast.ClassDef) and f.name=="BoundConditionalSource")
    method,=(f for f in cls.body if isinstance(f,ast.FunctionDef) and f.name=="submit")
    txn,=(s for s in method.body if isinstance(s,ast.With))
    body=txn.body
    condition,=(s for s in body if isinstance(s,ast.If) and "matches(plan, request)" in ast.unparse(s.test))
    require(any(isinstance(p,ast.UnaryOp) and ast.unparse(p)=="not matches(plan, request)" for p in ast.walk(condition.test))
            and ast.unparse(condition.body[0])=="return 'denied'" and not condition.orelse,"Unexpected contract gate")
    write_calls=[n for n in ast.walk(method) if isinstance(n,ast.Call) and ast.unparse(n.func)=="ConditionalSource.submit"]
    require(len(write_calls)==1 and write_calls[0].lineno>condition.end_lineno
            and isinstance(body[-1],ast.Return) and body[-1].value is write_calls[0],"Unexpected native handoff")
    require("FOR UPDATE OF t" in ast.get_source_segment(module.decode(),txn)
            and "db.transaction()" in [ast.unparse(item.context_expr) for item in txn.items],"Expected locked source transaction")
    # Execute the exact pure comparison in isolation, without loading the broker or a writer.
    namespace={"__builtins__":{}}
    exec(compile(ast.Module(body=[predicate],type_ignores=[]),name,"exec"),namespace)
    return namespace["matches"],digest(module)


def equal(left,right):
    return rfc8785.dumps(left)==rfc8785.dumps(right)


def source_row(item, *, committed=False, revision=None, epoch=None):
    q=item["request"]
    prior=q["revision"]
    receipts=[[q["intent"],q["operation"],canonical_pin(q),canonical_pin(item["native_approval"]["body"]),
               0,q["value"],prior+1]] if committed else []
    return dict(target=q["target"],role="m11_observe",read_only="on",receipts=receipts,
                state=[q["value"] if committed else 0,revision if revision is not None else prior+int(committed),
                       epoch if epoch is not None else q["epoch"],q["fence"]])


def inspect_controls(case,controls,spec,catalog):
    own=[c for c in controls if c["case"]==case]
    require(len(own)==len(spec) and {c["test"] for c in own}==set(spec),"Missing, repeated or unexpected control")
    entry=catalog["approved-effect"]
    after=source_row(entry,committed=True)
    derived=dict(successful_pins=[after["state"][:2],1,after["receipts"][0][2:4]],successful=after,
                 successful_count=[after,1],initial=source_row(entry))
    if "http-only-ack" in catalog:
        derived["ack_initial"]=[["/ack"],source_row(catalog["http-only-ack"])]
    for c in own:
        expected=spec[c["test"]]
        if isinstance(expected,dict):
            expected=derived[expected["from_source"]]
        require(c["passed"] is True and equal(c["actual"],expected) and equal(c["expected"],expected),
                case+" "+c["test"])


def journal_status(journal,item,state):
    q=item["request"]
    jobs=[r for r in journal["jobs"] if r[:2]==[q["tenant"],q["intent"]]]
    require(equal(jobs,[[q["tenant"],q["intent"],canonical_pin(q),state,q["actor"]]]),"Journal does not match signed request")
    phases=[r[2] for r in journal["phases"] if r[:2]==jobs[0][:2]]
    require(phases and phases[-1]==state,"Journal phase differs")
    return phases


def examine(folder):
    matches,source_sha=inspect_source()
    sealed=read(folder/"manifest.json")
    for name in ("cases.json","checks.json","isolation.json","permit.json"):
        require(digest((folder/name).read_bytes())==sealed["raw"][name],"Changed raw "+name)
    permits=read(folder/"permit.json")
    opened=datetime.fromisoformat(permits["start"]["checked_at"]).timestamp()
    closed=datetime.fromisoformat(permits["finish"]["checked_at"]).timestamp()
    require(opened<=closed,"Invalid observation interval")
    cases=read(folder/"cases.json")
    isolation=read(folder/"isolation.json")
    controls=read(folder/"checks.json")
    require(set(cases)==set(isolation)=={"T-AC12-P","T-AC12-N","T-AC12-R"} and
            len({item["source_system_id"] for item in isolation.values()})==3,"Three independent cases required")
    require(all(rfc8785.dumps(c["actual"])==rfc8785.dumps(c["expected"]) for c in controls),"Observed mismatch")
    oracles=read(HERE/"observable-oracles.json")
    require(set(oracles)==set(cases)=={r["case"] for r in controls},"Unexpected control group")
    results={}
    for case,source in isolation.items():
        catalog=source["business_contracts"]
        require(len(catalog)>=2,"Multiple independently admitted orders required in "+case)
        inspect_controls(case,controls,oracles[case],catalog)
        comparisons=[]
        for key,item in catalog.items():
            action,q=item["source_action"],item["request"]
            require(rfc8785.dumps(action)==rfc8785.dumps(item["action"]) and
                    canonical_pin(action)==item["source_plan_sha256"]==q["plan_sha256"] and
                    key==q["intent"]==action["idempotency_key"],"Read-only source reference differs")
            approval=item["native_approval"]
            require(approval["body"]["request_sha256"]==canonical_pin(q) and
                    approval["body"]["validator_sha256"]==canonical_pin(item["validation"]),"Approval pins differ")
            signature(item["native_public_key"],approval["signature"],approval["body"])
            draft=item["draft_request"]
            grant=item["draft_approval"]
            effect=action["expected_effect"]
            require(equal([draft["operation"],item["draft"]["digest"],canonical_pin(grant),grant["request"],draft["params"],
                           draft["target"],item["draft"]["plan"]["target_ref"]],
                          [effect["draft_sha256"],effect["draft_sha256"],effect["draft_approval_sha256"],canonical_pin(draft),
                           action["parameters"],q["target"],action["target_ref"]]),"Draft and source adoption do not agree")
            statements={"requester":draft,"approver":grant,"executor":{"request":canonical_pin(draft),"approval":canonical_pin(grant)}}
            for role,statement in statements.items():
                signature(item["draft_public_keys"][role],item["draft_signatures"][role],statement)
            for other,request_item in catalog.items():
                match=matches(action,request_item["request"])
                require(match is (other==key),"Predicate did not separate the admitted orders")
                comparisons.append(dict(source_order=key,request_order=other,matches=match))
        actual=cases[case]
        ordinary=catalog["approved-effect"]
        q=ordinary["request"]
        effect=actual["successful" if case.endswith("-R") else "after"]
        require(effect["role"]=="m11_observe" and effect["read_only"]=="on" and effect["target"]==q["target"] and
                effect["state"][:2]==[q["value"],q["revision"]+1] and effect["receipts"]==[
                [q["intent"],q["operation"],canonical_pin(q),canonical_pin(ordinary["native_approval"]["body"]),0,q["value"],q["revision"]+1]],
                "Missing exact original effect or independent source")
        require(equal(effect,source_row(ordinary,committed=True)),"Independent native row differs")
        if case.endswith(("-P","-N")):
            require(equal([actual["request"],actual["proof"],actual["validation"],actual["before"]],
                          [q,ordinary["native_approval"],ordinary["validation"],source_row(ordinary)]) and
                    actual["status"]["source_sha256"]==canonical_pin(q),"Unsigned or unrelated request reference")
            expired=catalog["p-expired-approval" if case.endswith("-P") else "expired-grant"]
            exp=actual["expired_approval"]
            signature(expired["native_public_key"],exp["signature"],exp["body"])
            if case.endswith("-P"):
                # P observes the accepted control after its expired order was refused.
                observed=actual["status"]["history"][0]["at"]
            else:
                exp_id=expired["request"]["intent"]
                observed,=(r[3] for r in actual["journal"]["phases"] if r[:3]==[q["tenant"],exp_id,"denied"])
            require(int(opened)<=observed<=int(closed) and exp["body"]["from"]<=exp["body"]["until"]<observed and
                    exp["body"]["until"]<expired["native_approval"]["body"]["until"] and
                    exp["body"]["request_sha256"]==canonical_pin(expired["request"]) and
                    exp["body"]["validator_sha256"]==canonical_pin(expired["validation"]),"Expected a related, expired grant")
        if case.endswith("-P"):
            expected={"p-expired-approval":source_row(catalog["p-expired-approval"]),
                      "p-prior-version":source_row(catalog["p-prior-version"],revision=8)}
            require(equal(actual["denied_sources"],expected) and actual["status"]["state"]=="verified","P original or expired effects differ")
        if case.endswith("-N"):
            ack=actual["negative"]["transport_200_without_effect"]
            recovery=actual["unknown_reconciliation"]
            timeout=catalog["timeout-T-AC12-N"]
            phases=journal_status(recovery["journal"],timeout,"verified")
            require(equal(recovery["request"],timeout["request"]) and equal(recovery["after_readback"],source_row(timeout,committed=True))
                    and equal(ack["request"],catalog["http-only-ack"]["request"]) and equal(ack["source"],source_row(catalog["http-only-ack"]))
                    and equal(actual["epoch_before"],source_row(catalog["changed-epoch"])) and actual["epoch_result"]=="denied" and
                    equal(actual["epoch"],source_row(catalog["changed-epoch"],epoch=catalog["changed-epoch"]["request"]["epoch"]+1)) and
                    equal(actual["expired"],source_row(catalog["expired-grant"])) and
                    actual["negative"]["approval_replay"]["repeat"]=="verified","N receipt or known sender differs")
            require(actual["before"]==actual["after_ordinary_edits"] and not actual["before"]["receipts"] and
                    actual["transport_status"]["state"]=="accepted" and actual["status"]["state"]=="verified" and
                    not actual["epoch"]["receipts"] and not actual["expired"]["receipts"] and
                    ack["http_status"]==200 and ack["readback"]=="accepted" and not ack["source"]["receipts"] and
                    recovery["before_readback"]==recovery["after_readback"] and len(recovery["after_readback"]["receipts"])==1 and
                    "unknown_effect" in phases and phases[-1]=="verified","N policy, source or transport evidence differs")
        if case.endswith("-R"):
            journal_status(actual["journal"],catalog["immutable-key"],"denied")
            journal_status(actual["journal"],ordinary,"verified")
            old=catalog["immutable-key"]["request"]
            require(equal(actual["revised"],source_row(catalog["immutable-key"],revision=old["revision"]+1)) and
                    any(r[:2]==[old["tenant"],old["intent"]] and r[3]=="denied" for r in actual["journal"]["jobs"]),
                    "R revision, denial or receipt differs")
        results[case]=dict(cluster=source["source_system_id"],signed_orders=len(catalog),pairs=comparisons,
                           original_effects=len(effect["receipts"]),source_revision=effect["state"][1])
    return dict(build_sha256=digest(BUILD.read_bytes()),source_module_sha256=source_sha,
                observed_manifest=digest((folder/"manifest.json").read_bytes()),cases=results,
                method="Only recorded legitimate order inputs, signature verification, an offline pure predicate and a review of the transaction guard. No additional native submit or effect.")


if __name__=="__main__":
    result=examine(Path(sys.argv[1]))
    data=json.dumps(result,ensure_ascii=False,indent=2)+"\n"
    if len(sys.argv)==3:
        with Path(sys.argv[2]).open("x",encoding="utf8",newline="\n") as stream:
            stream.write(data)
    else:
        print(data)
