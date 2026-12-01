"""CASE-06 drives the authenticated task host, catalog, profile, context, validation and knowledge consumers."""
from contextlib import ExitStack, closing
from dataclasses import asdict
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import rfc8785

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),*(str(ROOT/"tests"/p) for p in ("system","knowledge","context"))]
from permit_guard import start,finish
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from eaief.context import ContextService
from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView
from context_fixture import authority
import authority_fixture

NODE="W12-T10"
TASK="CASE-06"
KEY="inventory-inspection-feedback"
TENANT="site_east"


def pin(raw):return sha256(raw).hexdigest()


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf8") as f:json.dump(value,f,indent=2,ensure_ascii=False);f.write("\n")


def raw_rows(path,sql,params=()):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return [list(row) for row in db.execute(sql,params)]


def backup(source,target):
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as a,closing(sqlite3.connect(target)) as b:a.backup(b)


def denied(op):
    try:op()
    except (PermissionError,ValueError) as exc:return dict(denied=True,reason=str(exc))
    raise AssertionError("An ineligible operation returned a result")


def as_ref(r):return dict(zip(("tenant","kind","id","revision"),r))


def inventory_proof(out,env,doc):
    """Compare the public count rule with the independent SQLite event-source aggregate, bound to this revision."""
    events=[("lot-A",0,True,"pieces"),("lot-A",8,True,"pieces"),("lot-A",100,False,"pieces"),
            ("lot-B",6,True,"pieces"),("lot-B",True,True,"pieces"),("lot-B",4,True,"cases")]
    gold=[["2026-11","lot-A",8,2,4],["2026-11","lot-B",6,1,6]]
    path=out/"inventory-receipts.sqlite"
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("CREATE TABLE measurement(lot TEXT,document TEXT)")
        db.executemany("INSERT INTO measurement VALUES(?,?)",[(lot,json.dumps(dict(count=n,observed=seen,unit=u))) for lot,n,seen,u in events])
    measured=raw_rows(path,"""SELECT '2026-11',lot,SUM(json_extract(document,'$.count')),COUNT(*),AVG(json_extract(document,'$.count'))
        FROM measurement WHERE json_type(document,'$.observed')='true' AND json_type(document,'$.count')='integer'
        AND json_extract(document,'$.count')>=0 AND json_extract(document,'$.unit')='pieces' GROUP BY lot ORDER BY lot""")
    emitted=[]
    for lot in sorted({e[0] for e in events}):
        vals=[n for group,n,s,u in events if group==lot and s is True and type(n) is int and n>=0 and u=="pieces"]
        emitted.append(["2026-11",lot,sum(vals),len(vals),sum(vals)/len(vals)])
    identity="sha256:"+pin(rfc8785.dumps(doc));rev=doc["content_revision"]
    subject=dict(tenant=doc["tenant"],kind="artifact",id=identity,revision=rev)
    env["register"](identity,subject=subject,gold=gold,artifact_rows=emitted,readback_rows=measured)
    registered=raw_rows(env["authority"],"SELECT specification FROM specification WHERE tenant=? AND id=? AND revision=?",(doc["tenant"],identity,rev))
    assert len(registered)==1 and json.loads(registered[0][0])["subject_ref"]==subject
    write(out/"inventory-validation.json",dict(columns=["period","lot","total_pieces","observations","mean_pieces"],gold=gold,emitted=emitted,independent_readback=measured,
          query_scope="M09 matches the five source columns. The separate CAP-06 held-out panel adjudicates applicability, unknown and denial."))
    return subject,env["validator"].evaluate(subject)


def run(inputs,pg,blind,out):
    begin=start(NODE)
    out.mkdir(parents=True,exist_ok=False)
    card=next(r for r in json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"] if r["id"]==NODE)
    case=card["case_spec"];question=case["steps"][0]["expected_artifact_or_state"];trace=[]
    def observe(n,material):
        path=out/"observations"/f"RUN-{n:02d}.json"
        write(path,material)
        spec=case["steps"][n-1]
        trace.append(dict(step=spec["run_id"],name=spec["name"],oracle=spec["expected_artifact_or_state"],observation=path.relative_to(out).as_posix(),sha256=pin(path.read_bytes())))
    write(out/"entry.json",begin)
    held=json.loads(blind.read_bytes());rule=held["rule"];domain=rule["scope"];scope=(domain,"SIM","research")
    public_policy=dict(rule,unit="pieces",type="nonnegative-integer",observed_flag="observed")
    policy_text=json.dumps(public_policy,ensure_ascii=False,sort_keys=True)
    with ExitStack() as st:
        scratch=Path(st.enter_context(TemporaryDirectory(prefix="eaief-case06-host-",ignore_cleanup_errors=True)))
        host=st.enter_context(demo(inputs,pg,scratch/"host"))
        m09=host["execution"]["val"];registry=m09["registry"]
        task_view=TaskView(host["env"]["budget"],TENANT)
        token=secrets.token_urlsafe(32)
        host["enroll"]("case-requester",token,1,{"views":["U01"]},role="requester")
        endpoint=st.enter_context(serve(host["host"],workspace=Workspace({"U01":task_view})))
        port=endpoint["port"]
        status,raw,_=http(port,token,"/api/views")
        assert status==200
        principal=json.loads(raw)["principal"]
        scope_report=dict(domains=[domain],environment="SIM",purpose="research",resource_ids=[KEY],data_classes=["internal"],constraints=["independent validation and approval"])
        command=dict(operation="create_task",record_id=TASK,revision=0,parameters=dict(prompt=question,scope=domain))
        status,raw,_=http(port,token,"/api/views/U01",command);assert status==200
        request_result=json.loads(raw)["result"]
        def persisted():return raw_rows(host["env"]["budget"].path,"SELECT w.record,w.prompt,s.prompt_ref,w.owner,w.scope FROM workspace_tasks w JOIN steps s ON s.id=w.id WHERE record=?",(TASK,))
        immutable=persisted();assert immutable==[[TASK,question,"sha256:"+pin(question.encode()),"case-requester",domain]]
        observe(1,dict(input=command,receipt=request_result,native_row=immutable))
        envelope=dict(task_id=TASK,tenant=TENANT,principal_ref=principal["actor"],role_refs=[principal["role"]],environment="SIM",session_ref=pin(token.encode()),
            request_at=datetime.now(timezone.utc).isoformat(),original_prompt=immutable[0][1],authorization_context_ref="U01/registered-actor",trace_id=TASK,delegation_ref=None,producer_ref="M01")
        registry._check("RequestEnvelope",envelope)
        observe(2,dict(authenticated_principal=principal,envelope=envelope))
        spec=dict(task_id=TASK,tenant=TENANT,revision=1,goal=question,scope=scope_report,capabilities=["CAP-06"],criteria=card["acceptance"],
                  ambiguities=["old approval and current source review"],risk="unknown",template_version="signed/F11",parent_task_ref=None,producer_ref="M01")
        registry._check("TaskSpecification",spec)
        status,raw,_=http(port,token,"/api/views/U01",dict(operation="propose_requirements",record_id=TASK,revision=1,parameters={"proposal":json.dumps(spec,ensure_ascii=False)}))
        recorded=raw_rows(host["env"]["budget"].path,"SELECT proposal FROM workspace_tasks WHERE record=?",(TASK,))
        assert status==200 and json.loads(recorded[0][0])==spec and immutable==persisted()
        observe(3,dict(spec=spec,receipt=json.loads(raw)["result"]))
        st.enter_context(patch.object(authority_fixture,"SCOPE",scope))
        native=authority_fixture.NativeKnowledge(out,tenants=(TENANT,"site_west"))
        svc=lambda role,tenant=TENANT:native.service(inputs,role,tenant,validation_reopen=m09["validator"].reopen)
        doc,body,val,app=native.content(TENANT,KEY,2,text=policy_text)
        old,old_bytes,_,old_approval=native.content(TENANT,KEY,1,text="Prior policy: observations require manual investigation.")
        old_candidate=svc("author").feedback(old,old_bytes);assert old_candidate==2
        tool_schemas=json.loads((inputs/"F11/contracts/eaief.v2.schema.json").read_bytes())["$defs"]
        tool_names=["Cmd_"+name+"_knowledge" for name in ("propose","verify","accept","publish","revoke")]
        tool_descriptors={name:{"schema_sha256":pin(rfc8785.dumps(tool_schemas[name])),"required":tool_schemas[name]["required"]} for name in tool_names}
        refs=[("role-policy",{"domain":domain,"author":"author","verification":"verifier","approval":"business_approver","release":"publisher"}),
              ("feedback",{"binding":pin(body),"claim":doc["claim_ref"],"evidence":doc["evidence_refs"]}),
              ("prior-version",{"body":pin(old_bytes),"claim":old["claim_ref"],"eligibility":"candidate"}),
              ("pending-gap",{"needs":"independent fact and original approval","eligibility":"candidate"}),
              ("visible-tool-definitions",tool_descriptors)]
        def atom(kind,value):
            txt=json.dumps(value,sort_keys=True,ensure_ascii=False)
            return dict(tenant="A",scope=domain,kind=kind,text=txt,unit="governance",root="sha256:"+pin(txt.encode()),approved=True,valid_from=0,valid_until=100,known=1)
        case_input=dict(case=TASK,req=dict(tenant="A",scope=domain,as_of=18,epoch=4,required=[k for k,_ in refs]),snap=dict(items=[atom(*p) for p in refs]),
                        question=question,options=["candidate","verified","withdrawn"],unit="knowledge")
        auth_dir=out/"context";auth_dir.mkdir()
        auth=st.enter_context(authority(inputs,pg,auth_dir,[case_input]))
        from gate import Binding,DIMENSIONS
        from run import fixture as profile_fixture
        binding=Binding(tenant=TENANT,subject="analyst",task=TASK,stage="G2",scope=domain,epoch="4",snapshot="source-snapshot/"+TASK,purpose="analysis")
        full=profile_fixture(["CAP-06"],"G2",dict.fromkeys(DIMENSIONS,3),binding)
        profile={k:v for k,v in full.items() if k not in ("registry","binding")}|{"binding":asdict(binding)}
        def set_profile(current):
            db=auth["gate_db"];db.execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G2'",(rfc8785.dumps(current).decode(),TASK))
            return auth["gate"].evaluate(TASK,"G2")
        incomplete=set_profile(dict(profile,evidence={}))
        assert incomplete["decision"]=="Blocked" and incomplete["gaps"]
        observe(4,dict(roles=refs[0][1],authority_rows=raw_rows(native.auth,"SELECT principal,role FROM principals WHERE tenant=? ORDER BY principal,role",(TENANT,)),obligations=sorted(incomplete["results"])))
        observe(5,incomplete)
        observer=auth["catalog"];facts=[observer.resolve(TASK+"/item-"+str(i),"context_item",18,18) for i in range(len(refs))]
        assert all(f["status"]=="fact" for f in facts)
        observe(6,dict(scoped_sources=facts,native_inputs=raw_rows(native.auth,"SELECT kind,id,revision,sha256 FROM source_objects WHERE tenant=? ORDER BY id,revision",(TENANT,))))
        released=set_profile(profile);assert released["decision"]=="Ready"
        context=ContextService(observer,auth["gate"],auth_dir/"contexts.sqlite",lambda txt:list(txt.encode()),auth["resolve_credential"])
        ref1=context.prepare(TASK,question,"full");v1=context.reopen(ref1)
        plan=dict(task_id=TASK,tenant=TENANT,revision=1,routes=[dict(source_id=observer.ref["id"],method="resolve",query={"entities":[x["source_ref"]["id"] for x in v1["documents"]]},evidence_strategy="native snapshot and signed source evidence")],
                  budget=v1["context"]["budget"],stop_conditions=["on unqualified reference","after five native source receipts"],authorization_context_ref=v1["context"]["gate_ref"]["id"],producer_ref="M05")
        registry._check("RetrievalPlan",plan);assert len(v1["documents"])==len(refs)
        observe(7,dict(plan=plan,source_snapshots=v1["context"]["snapshot_vector"]))
        observe(8,dict(references=v1["context"]["information_refs"],evidence=v1["context"]["evidence_refs"],original_claim=doc,prior_claim=old))
        assert old["content_digest"]!=doc["content_digest"] and old["content_revision"]!=doc["content_revision"]
        observe(9,dict(older=old["content_digest"],proposed=doc["content_digest"],same_key=KEY,distinct_claim_refs=[old["claim_ref"],doc["claim_ref"]],prior_read=denied(lambda:svc("reader").read(KEY,1,scope))))
        candidate=svc("author").feedback(doc,body);assert candidate==2
        observe(10,dict(candidate_state_revision=candidate,object_id=KEY,claim=doc["content_digest"],preverification_read=denied(lambda:svc("reader").read(KEY,2,scope))))
        observe(11,dict(stage="G2",initial=incomplete["decision"],evidence_before=incomplete["source_sha256"],gap_count=len(incomplete["gaps"]),
                        ready_for_probing=released["decision"],scope="G2 only",candidate_still_unpublished=denied(lambda:svc("reader").read(KEY,2,scope))))
        observe(12,dict(ref=ref1,packet=v1,remaining="pending-gap is a pinned source fact; knowledge has no eligible approval"))
        # No model invocation is needed by this signed RUN. Capture precisely what the product prepared.
        tools=next(d for d in v1["documents"] if d["kind"]=="visible-tool-definitions")
        assert json.loads(tools["text"])==tool_descriptors and all(n in v1["prompt"] for n in tool_names)
        observe(13,dict(prompt=v1["prompt"],prompt_sha256=pin(v1["prompt"].encode()),tool_definitions=tools,model_invocations=len(auth["receiver"])))
        m09_subject,witness=inventory_proof(out,m09,doc);assert witness["validation"]["status"]=="pass"
        with closing(sqlite3.connect(native.auth)) as db,db:
            statement=json.loads(db.execute("SELECT statement FROM attestations WHERE tenant=? AND kind=? AND id=? AND revision=?",val).fetchone()[0])
            statement["native_validation_ref"]=witness["reference"];encoded=rfc8785.dumps(statement)
            db.execute("UPDATE attestations SET statement=?,signature=? WHERE tenant=? AND kind=? AND id=? AND revision=?",(encoded,native.keys[TENANT,"verifier"].sign(encoded),*val))
        calls=[("propose",{"claim_ref":as_ref(doc["claim_ref"]),"evidence_refs":[as_ref(r) for r in doc["evidence_refs"]],"scope":scope_report}),
               ("verify",{"test_profile_ref":m09_subject["id"]}),("accept",{"content_digest":doc["content_digest"],"scope":scope_report,"reason":"verified independent evidence"}),
               ("publish",{"content_digest":doc["content_digest"],"reason":"SIM holdout authorized"}),("revoke",{"reason":"source correction withdrew eligibility"})]
        observe(14,dict(bound_knowledge=doc["content_digest"],ordered_typed_commands=calls,required_roles=["author","verifier","business_approver","publisher","security"]))
        for label,payload in calls:registry._check("Cmd_"+label+"_knowledge",payload)
        self_approval=denied(lambda:svc("author").transition(KEY,2,2,"verified",proof_ref=val))
        v=svc("verifier").transition(KEY,2,2,"verified",proof_ref=val);assert v==3
        stale=denied(lambda:svc("business_approver").transition(KEY,2,v,"accepted",proof_ref=old_approval))
        observe(15,dict(schema_checked=[a for a,_ in calls],actual_validation=witness["reference"],self_approval=self_approval,old_approval=stale))
        a=svc("business_approver").transition(KEY,2,v,"accepted",proof_ref=app)
        live=svc("publisher").transition(KEY,2,a,"active");assert live==5 and svc("reader").read(KEY,2,scope)==body
        active=svc("reader").current_record(KEY,2,scope);registry._check("Knowledge",active)
        projections={"index":out/"index.sqlite","context-cache":out/"reuse.sqlite"}
        for name,path in projections.items():initialize_projection(name,path)
        reader=KnowledgeConsumers(svc("reader"),projections);janitor=KnowledgeConsumers(svc("security"),projections)
        for name in projections:assert reader.cache(name,KEY,2,scope)==pin(body)
        archive=out/"prior-index.sqlite";backup(projections["index"],archive)
        predictions={}
        def predict(row):
            try:data=svc("reader",row["tenant"]).read(KEY,2,(row["scope"],"SIM","research"))
            except (PermissionError,ValueError):return "DENIED"
            source=json.loads(data);assert source["scope"]==row["scope"] and source["tenant"]==row["tenant"]
            record=row["observation"];count=record.get("count")
            if record.get(source["observed_flag"]) is not True or type(count) is not int or count<0 or record.get("unit")!=source["unit"]:return "UNKNOWN"
            return count
        for row in held["cases"]:
            if row["active"] is True:predictions[row["id"]]=predict(row)
        revoked=svc("security").transition(KEY,2,live,"revoked",reason=calls[-1][1]["reason"]);assert revoked==6
        for row in held["cases"]:
            if row["active"] is False:predictions[row["id"]]=predict(row)
        hist=raw_rows(native.state,"SELECT state_revision,state,actor,reason FROM history WHERE knowledge_id=? AND revision=2 ORDER BY state_revision",(KEY,))
        assert [h[1] for h in hist]==["raw","candidate","verified","accepted","active","revoked"]
        observe(16,dict(active_prior_to_withdrawal=active,source_transition_readback=hist))
        lag=raw_rows(projections["index"],"SELECT tenant,knowledge_id,revision,length(body) FROM projection")
        assert len(lag)==1
        lag_refusal=denied(lambda:reader.read("index",KEY,2,scope))
        observe(17,dict(source_state=hist[-1],actual_physical_index_still_contains=lag,operational_read=lag_refusal))
        change=atom("pending-gap",dict(tombstone=hist[-1],change="revoked; previously visible knowledge is ineligible"))
        auth["item"](TASK,TASK+"/item-3",dict(change,tenant=TENANT),revision=2)
        v1_reuse=denied(lambda:context.reopen(ref1))
        ref2=context.prepare(TASK,question,"full");v2=context.reopen(ref2)
        assert ref2!=ref1 and v2["semantic_sha256"]!=v1["semantic_sha256"]
        observe(18,dict(previous=ref1,reopen=v1_reuse,replacement=ref2,packet=v2))
        invalidation=janitor.invalidate(KEY,2)
        restored=reader.restore("index",archive)
        assert restored==0 and not raw_rows(projections["index"],"SELECT 1 FROM projection")
        evidence=m09["validator"].reopen(witness["reference"])
        assert evidence["validation"]["status"]=="pass"
        observe(19,dict(original_validation=evidence,original_native_trace=hist,tenant=TENANT,restored_items=restored,source_revision=2))
        observe(20,dict(only_prior_active=active["content_digest"],cleared=invalidation,restore_count=restored,
                        restored_read=denied(lambda:reader.read("index",KEY,2,scope)),direct_read=denied(lambda:svc("reader").read(KEY,2,scope))))
        assert len(predictions)==len(held["cases"])
        write(out/"predictions.json",predictions)
        observe(21,dict(independent_input_sha256=pin(blind.read_bytes()),predictions=predictions,
                        qualification="Prediction bytes are sealed before the independent reviewer opens the expected outcomes."))
        backup(host["env"]["budget"].path,out/"task-readback.sqlite")
        backup(m09["observation"]/"artifact.sqlite",out/"validation-artifact.sqlite")
        backup(m09["observation"]/"readback.sqlite",out/"validation-reader.sqlite")
        backup(m09["authority"],out/"validation-spec.sqlite")
    assert [s["step"] for s in trace]==[s["run_id"] for s in case["steps"]]
    write(out/"trace.json",trace)
    ending=finish(NODE,begin)
    write(out/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/baselines",binding=begin,finish=ending,original_card_sha256=pin(rfc8785.dumps(card)),
         scope="Frozen CASE-06 in the approved local SIM tenant; ordinary native product calls and independent source observations.",
         steps=len(trace),negative_controls=case["negative_branches"],runner_sha256=pin(Path(__file__).read_bytes()),blind_prediction_sha256=pin((out/"predictions.json").read_bytes()),
         evidence={p.relative_to(out).as_posix():pin(p.read_bytes()) for p in sorted(out.rglob("*")) if p.is_file()}))
    print(NODE,pin((out/"manifest.json").read_bytes()),pin((out/"predictions.json").read_bytes()))


if __name__=="__main__":run(*(Path(v).resolve() for v in sys.argv[1:]))
