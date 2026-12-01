"""Run distinct business-boundary holdouts for the nine view experiments."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import unittest


def run(data, out):
    sys.path[:0]=[str(data/"F11/f1/p01"),str(data/"F11/f1/knowledge")]
    import test_p01 as sim
    from test_records import SemanticTests
    from test_knowledge import Governance
    rows={f"U{i:02}":[] for i in range(1,10)}
    def record(node,label,actual,expect):
        rows[node].append(dict(case=label,actual=actual,expected=expect,passed=actual==expect))
        if actual!=expect:
            raise AssertionError(label)
    def suite(node,type_,names):
        for name in names:
            result=unittest.TestResult()
            type_(name).run(result)
            record(node,name,[result.testsRun,len(result.errors),len(result.failures)],[1,0,0])
    fx=sim.ContractTests()
    fx.setUp()
    def call(node,op,label,expected,**kw):
        code,response=fx.call(op,**kw)
        record(node,label,[code,response.get("code")],[*expected])
        return response
    try:
        call("U01","create_task","original-prompt", (202,None),body=sim.EX["Cmd_create_task"],key="prompt")
        call("U01","create_task","prompt-replacement-conflicts",(409,"IDEMPOTENCY_CONFLICT"),
             body={**sim.EX["Cmd_create_task"],"original_prompt":"changed local prompt"},key="prompt")
        call("U01","create_task","user-cannot-set-gate",(422,"INVALID_SCHEMA"),body={**sim.EX["Cmd_create_task"],"gate":"Ready"},key="fake-gate")
        call("U02","register_source","credential-ref-accepted",(202,None),body={**sim.fixture("register_source"),"auth_ref":"vault:sim-alias"},key="ref")
        call("U02","register_source","inline-credential-field-refused",(422,"INVALID_SCHEMA"),
             body={**sim.fixture("register_source"),"credential_value":"synthetic-only"},key="literal")
        suite("U03",SemanticTests,["test_fact_integrity_and_scope","test_fact_counterevidence_and_revocation","test_valid_asof_known_and_uncertainty"])
        call("U04","project_context","hidden-context-proposal-refused",(422,"INVALID_SCHEMA"),body={**sim.fixture("project_context"),"private_reasoning":"synthetic"},key="hidden")
        context=fx.call("project_context",key="generation-a")[1]
        call("U04","project_context","stale-reprojection-refused",(412,"STALE_REVISION"),etag='"0"',key="generation-b")
        record("U04","context-command-is-only-admission",context["state"],"queued")
        for kind,klass in [("query","QueryPlan"),("engineering","EngineeringPlan"),("action","ActionIntent")]:
            plan=sim.sample(sim.DEFS[klass]);plan["task_id"]="local"
            proposals={"proposal":{"kind":kind,kind:plan}}
            sim.checked("Cmd_propose_plan",proposals)
            call("U05","propose_plan","admit-"+kind,(202,None),body=proposals,key="plan-"+kind)
        call("U05","propose_plan","direct-statement-field-refused",(422,"INVALID_SCHEMA"),body={"sql":"synthetic literal"},key="untyped")
        suite("U06",SemanticTests,["test_bound_approval_canonicalization"])
        with closing(sqlite3.connect(fx.path)) as conn,conn:
            conn.execute("update target set requester='approver-user' where kind='approval-requests'")
        call("U06","decide_approval","self-approval",(403,"APPROVAL_BINDING_OR_SEPARATION"),key="self")
        suite("U07",SemanticTests,["test_verified_receipt_requires_readback"])
        call("U07","request_compensation","request-compensation",(202,None),key="separate-compensation")
        call("U07","request_compensation","user-cannot-assert-compensated",(422,"INVALID_SCHEMA"),body={**sim.fixture("request_compensation"),"completed":True},key="fake-effect")
        suite("U08",Governance,unittest.defaultTestLoader.getTestCaseNames(Governance))
        call("U09","start_benchmark","revoked-benchmark-manifest",(403,"REFERENCE_HIDDEN"),
             body={"manifest_ref":{**sim.fixture("start_benchmark")["manifest_ref"],"revision":10000}},key="unseen")
        call("U09","start_benchmark","may-not-self-certify-score",(422,"INVALID_SCHEMA"),
             body={**sim.fixture("start_benchmark"),"official_score":100},key="fake-score")
    finally:
        fx.doCleanups()
        for node, values in rows.items():
            folder=out/("X-SCOPE-W11-"+node)/"domain-001"
            folder.mkdir(parents=True,exist_ok=False)
            (folder/"observations.jsonl").write_text("".join(json.dumps(value,ensure_ascii=False)+"\n" for value in values),encoding="utf8")
    print({node:len(values) for node,values in rows.items()})


if __name__=="__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
