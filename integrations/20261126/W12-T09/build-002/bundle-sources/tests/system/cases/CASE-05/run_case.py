"""Run the signed CASE-05 scenario against local product ports and independently read the source."""
from contextlib import closing, ExitStack
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / p) for p in (".", "src", "tests/system", "tests/execution", "tests/knowledge")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from authority_fixture import NativeKnowledge, SCOPE
from broker_fixture import execution_fixture
from capability_fixture import planning_fixture, item, encoded, pin
from eaief.execution import adopt
from eaief.approval import provision
from eaief.reconciliation import Reconciler
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView
from permit_guard import start, finish

NODE = "W12-T09"
TASK = "CASE-05"
TENANT = "site_east"
ORDER = "W-100"
QUESTION = "Submits a controlled business state change, setting the number of synthetic W-100 orders to 7, requiring separate approval on source version 7 and independent readback."


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf8")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def rejected(call):
    try:
        call()
    except (ValueError, PermissionError):
        return True
    return False


def source_evidence(fixture, request):
    with fixture["witness"]() as db:
        row = db.execute("SELECT value,revision,epoch,fence FROM eaief_exec.targets WHERE tenant=%s AND id=%s",
                         (request["tenant"], request["target"])).fetchone()
        receipts = db.execute("""SELECT intent,operation,request_sha256,approval_sha256,before_value,after_value,revision
            FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision""",
            (request["tenant"], request["target"])).fetchall()
        role, mode = db.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
    return dict(target=request["target"], state=list(row), receipts=[list(r) for r in receipts], role=role, read_only=mode)


def draft_approval(env, plan):
    keys = env["approval_keys"]
    provision(env["approval_source"], TENANT, ORDER, 1, 7, {k:v.public_key().public_bytes_raw() for k,v in keys.items()})
    req = dict(operation=plan["digest"], tenant=TENANT, subject="requester", target=ORDER, environment="isolated-sim",
               revision=7, epoch=1, purpose="bounded-test", effect="append-marker", params=plan["plan"]["parameters"])
    now = int(time.time())
    grant = dict(request=pin(req), expires=now+300, **{"from":now-5}, signer="approver", subject="requester",
                 delegate="executor", max_quantity=7)
    msgs = (req, grant, dict(request=pin(req), approval=pin(grant)))
    sigs = {r:keys[r].sign(encoded(msg)) for r,msg in zip(("requester","approver","executor"),msgs)}
    return req, grant, sigs


def prepare_gate(env):
    """Provide a controlled CAP-05 TaskSpec and remove one hard fact before re-observing it."""
    import gate
    import run as frozen_fixture
    auth = env["authority"]
    db = auth["gate_db"]
    binding = gate.Binding(**json.loads(db.execute("SELECT document FROM task_specs WHERE task=?", (TASK,)).fetchone()[0])["binding"])
    source = frozen_fixture.fixture(["CAP-05"], "G2", dict.fromkeys(gate.DIMENSIONS,3), binding)
    spec = {k:v for k,v in source.items() if k not in ("registry","binding")}|{"binding":asdict(binding)}
    def replace(doc):
        db.execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G2'", (encoded(doc).decode(),TASK))
    hard = next(k for k,r in gate.select(auth["gate"].registry,["CAP-05"],"G2").items() if r["level"]=="hard")
    missing = deepcopy(spec)
    del missing["evidence"][hard]
    replace(missing)
    initial = auth["gate"].evaluate(TASK,"G2")
    assert initial["decision"] == "Blocked" and hard in {g["requirement"] for g in initial["gaps"]}
    return spec, initial, lambda: replace(spec)


def run(inputs, pg, out, build):
    permit = start(NODE,build=build)
    out.mkdir(parents=True, exist_ok=False)
    checks, trace, negatives = [], [], {}
    def verify(label, actual, expected):
        entry = dict(test=label, observed=actual, expected=expected, passed=actual==expected)
        checks.append(entry)
        if not entry["passed"]:
            write(out/"failed-checks.json", checks)
            raise AssertionError(entry)
    def observe(number, source, actual):
        trace.append(dict(step="RUN-%02d"%number, source=source, observed=actual))
    order_ref = dict(tenant=TENANT, kind="source", id=ORDER, revision=7)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        temp = Path(scratch)
        with ExitStack() as stack:
            env=stack.enter_context(planning_fixture(inputs,pg,temp/"scenario",task=TASK,profile_change={"target_ref":order_ref,"target_version":"7"}))
            host=stack.enter_context(demo(inputs,pg,temp/"host"))
            f=host["execution"]
            auth = env["authority"]
            view = TaskView(env["budget"],TENANT)
            token=secrets.token_urlsafe(32)
            host["enroll"]("operator",token,1,{"views":["U01"]},role="requester")
            server=stack.enter_context(serve(host["host"],workspace=Workspace({"U01":view})))
            def command(name,revision,args):
                status,raw,_=http(server["port"],token,"/api/views/U01",
                                  dict(operation=name,record_id=TASK,revision=revision,parameters=args))
                verify(name+" HTTP response",status,200)
                return json.loads(raw)["result"]
            status,raw,_=http(server["port"],token,"/api/views")
            verify("authenticated local host read",status,200)
            actor=json.loads(raw)["principal"]
            raw_scope = "SIM / CAP-05 / W-100 / version 7"
            created = command("create_task",0,dict(prompt=QUESTION,scope=raw_scope))
            observe(1,"M03 TaskView.create_task",created|{"prompt_digest":sha256(QUESTION.encode()).hexdigest()})
            one = view.list(actor)[0]
            verify("unchanged original text",one["prompt"],QUESTION)
            broker = f["client"]()
            verify("operator identified by source PostgreSQL session", broker.source.identity(TENANT),actor["actor"])
            verify("other operator gets no workspace row",view.list(dict(actor,actor="other-actor")),[])
            observe(2,"M03 TaskView read and M11 authenticated source role",dict(tenant=TENANT,actor=actor["actor"],scope=one["scope"],prompt=one["prompt"]))
            spec,blocked,restore = prepare_gate(env)
            typed_spec=dict(task_id=TASK,tenant=TENANT,revision=1,goal=QUESTION,capabilities=["CAP-05"],
                            scope=dict(domains=["order-control"],environment="SIM",purpose="bounded-test",resource_ids=[ORDER],
                                       data_classes=["internal"],constraints=["native current action approval","source readback"]),
                            criteria=["One authorized order change, no repeated effect, exact native readback"],ambiguities=[],
                            risk="unknown",template_version="signed/F11",parent_task_ref=None,producer_ref="M01")
            f["val"]["registry"]._check("TaskSpecification",typed_spec)
            observe(3,"M02-checked TaskSpecification and M04 CAP-05 scoped G2 profile",dict(task=typed_spec,binding=spec["binding"],caps=spec["caps"],original=pin(spec)))
            profile = dict(target=ORDER,parameters={"quantity":7},source_revision=7,approval="bound M10 and native source",postcondition={"value":7,"revision":8})
            command("propose_requirements",created["revision"],{"proposal":encoded(dict(task=typed_spec,profile=profile)).decode()})
            verify("profile and task recorded by workspace",json.loads(view.list(actor)[0]["proposal"]),dict(task=typed_spec,profile=profile))
            observe(4,"M03 persisted typed requirement proposal",profile)
            observe(5,"M04 current hard gap rows",blocked["gaps"])
            f["register"](ORDER)
            f["admin"].execute("UPDATE eaief_exec.targets SET revision=7 WHERE tenant=%s AND id=%s",(TENANT,ORDER))
            initial = source_evidence(f,dict(tenant=TENANT,target=ORDER))
            verify("registered isolated order",[initial["state"],initial["role"],initial["read_only"]],[[0,7,1,1],"m11_observe","on"])
            observe(6,"PostgreSQL source snapshot under m11_observe",initial)
            auth["grant"](TASK,2,dict(question=QUESTION))
            verify("hard gap prevents context creation", rejected(lambda:env["contexts"].prepare(TASK,QUESTION,"full")),True)
            restore()
            source_document = dict(target=ORDER,source_revision=7,source_state=initial["state"],condition=profile,lookup="native receipt by immutable intent")
            entity = TASK+"/native-order"
            auth["item"](TASK,entity,dict(item(TASK,"native-order",source_document),tenant=TENANT))
            auth["grant"](TASK,3,dict(question=QUESTION,entities=auth["grants"][TASK]["entities"]+[entity],required=["plan-profile","native-order"]))
            ctx = env["contexts"].prepare(TASK,QUESTION,"full")
            packet = env["contexts"].reopen(ctx)
            context = packet["context"]
            observe(7,"M05 selected source snapshot, read budget and receiver bounds",dict(budget=context["budget"],selection=context["selection_log"],vector=context["snapshot_vector"]))
            order_doc=next(d for d in packet["documents"] if d["kind"]=="native-order")
            verify("source data and independently read revision",json.loads(order_doc["text"]),source_document)
            observe(8,"M03 catalog-backed M05 pinned order",order_doc)
            verify("one scoped entity plus source root",[order_doc["root"],ctx["tenant"]],["sha256:"+pin(source_document),TENANT])
            observe(9,"M05 exact source and evidence alignment",dict(source=order_doc["source_ref"],evidence=order_doc["evidence_ref"],root=order_doc["root"]))
            observe(10,"M11 independently observed business state; no proposed effect inferred",dict(current_value=initial["state"][0],revision=initial["state"][1],historical_receipts=initial["receipts"]))
            restored = auth["gate"].evaluate(TASK,"G2")
            verify("missing/restored floor decisions",[blocked["decision"],restored["decision"]],["Blocked","Ready"])
            observe(11,"M04 decision and separately reopened evidence",dict(before=blocked,after=restored))
            observe(12,"M05 immutable pre-effect context",dict(reference=ctx,context=context,known_gap="no native source receipt before handoff"))
            tools = [d for d in packet["documents"] if d["kind"].startswith("capability-")]
            verify("four typed tool definitions",len(tools),4)
            observe(13,"M05 reopened exact projected prompt and visible tool schema",dict(prompt=packet["prompt"],tools=tools,model_calls=len(auth["receiver"])))
            action=env["planner"].propose(ctx,"action",dict(quantity=7))
            req,grant,sigs=draft_approval(env,action)
            verify("M10 confirms exact separately scoped proposal",env["planner"].approval_matches(action["reference"],req,grant,sigs),True)
            # The M07 marker draft cannot authorize set_quantity. The source owner admits a distinct exact action.
            effect_plan=deepcopy(action["plan"])
            effect_plan.update(capability_ref=dict(tenant=TENANT,kind="capability",id="SIM/set_quantity",revision=1),
                               expected_effect=dict(operation="set_quantity",target=ORDER,before_revision=7,after_revision=8,after_value=7,
                                                    draft_sha256=action["digest"],draft_approval_sha256=pin(grant)),
                               idempotency_key=TASK+"-effect",recovery_mode="reconcile")
            effect_plan["expected_effect"].update(actor="operator",epoch=1,fence=1)
            effect_plan["scope"].update(purpose="bounded-test",resource_ids=[ORDER])
            f["val"]["registry"]._check("ActionIntent",effect_plan)
            effect_digest=pin(effect_plan)
            if adopt(f["admin"],f["val"]["registry"],TENANT,ORDER,effect_plan)!=effect_digest:
                raise ValueError("Source did not adopt the declared exact action")
            with f["witness"]() as db:
                enrolled=db.execute("SELECT plan_sha256 FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(TENANT,ORDER)).fetchone()[0]
            verify("source independently confirms qualified action binding",enrolled,effect_digest)
            observe(14,"M07 draft, M10 approval, and separately enrolled exact F11 ActionIntent",
                    dict(draft=action,approval_sha256=pin(grant),signed_request=req,execution_action=effect_plan,source_enrolled_sha256=enrolled))
            q=f["request"](effect_plan["target_ref"]["id"],effect_plan["idempotency_key"],revision=int(effect_plan["expected_target_version"]),
                           operation=effect_plan["expected_effect"]["operation"],plan_sha256=enrolled,value=effect_plan["parameters"]["quantity"])
            valid=f["validated"](q)
            proof=f["approve"](q,valid)
            verify("M09 validates independently registered exact action subject",f["val"]["validator"].reopen(valid)["validation"]["subject_ref"]["id"],pin(q))
            verify("source typed preflight rejects changed parameters",rejected(lambda:broker.submit(q|{"value":6},valid,proof)),True)
            for branch,change in (("different-effect-key",dict(intent="changed-key")),
                                  ("different-effect-kind",dict(intent="changed-operation",operation="compensate",compensates=q["intent"]))):
                other=q|change
                current=f["validated"](other)
                # Even if M09 revalidates the different request, the original signed native grant cannot authorize it.
                verify(branch,rejected(lambda:broker.submit(other,current,proof)),True)
                verify(branch+" native effects",len(source_evidence(f,q)["receipts"]),0)
            observe(15,"M09 and native transaction requirements; distinct native effect approval",dict(request=q,validation=valid,approval=proof["body"]))
            recovery=Reconciler(broker)
            verify("persist immutable intent before handoff",recovery.prepare(q),"prepared")
            original=broker.source.submit
            def lose_after_commit(request, approval):
                reply=original(request,approval)
                verify("native source committed before response lost",reply,"accepted")
                raise OSError("SIM: transport reply lost after native transaction returned")
            broker.source.submit=lose_after_commit
            verify("broker preserves original unconfirmed effect",broker.submit(q,valid,proof),"unknown_effect")
            verify("exact duplicate before observation stays unknown",broker.submit(q,valid,proof),"unknown_effect")
            committed=source_evidence(f,q)
            verify("native effect count and revision",[len(committed["receipts"]),committed["state"][:2]],[1,[7,8]])
            observe(16,"M11 native committed order and independent PG effect marker",committed)
            observe(17,"M11 broker durable states following actual commit",broker.status(TENANT,q["intent"]))
            broker.source.submit=original
            state=Reconciler(f["client"]()).reconcile(TENANT,q["intent"])
            verify("after recovery, explicit independent native readback",state,"verified")
            newer=source_document|dict(source_revision=8,source_state=committed["state"],receipt=committed["receipts"][0])
            auth["item"](TASK,entity,dict(item(TASK,"native-order",newer),tenant=TENANT),revision=2)
            ctx2=env["contexts"].prepare(TASK,QUESTION,"full")
            verify("revised source invalidates previous projected package",rejected(lambda:env["contexts"].reopen(ctx)),True)
            observe(18,"M05 revised snapshot and fresh M11 status",dict(reference=ctx2,prior=ctx,source=newer))
            negative_controls(f,broker,q,valid,proof,negatives,verify)
            final=source_evidence(f,q)
            verify("final witness exact one original source mutation",final,committed)
            observe(19,"independent PG read-only witness, original validation and rejected negatives",dict(source=final,validation=valid,negative=negatives))
            actual=broker.status(TENANT,q["intent"])
            verify("positive operation final",actual["state"],"verified")
            observe(20,"M11 original operation state with source effect and durable history",actual)
            # M13 needs the raw claim and its original evidence in a separate scoped authority.
            native=NativeKnowledge(temp,tenants=(TENANT,))
            key=TASK+"-bounded-feedback"
            content=encoded(dict(source=q["intent"],state=state,reply_lost=True,compensation=negatives["compensation_failed"])).decode()
            doc,body,_,_=native.content(TENANT,key,1,text=content)
            with closing(sqlite3.connect(native.auth)) as db,db:
                db.execute("DELETE FROM attestations")
            version=native.service(inputs,"author",TENANT).feedback(doc,body)
            verify("unapproved candidate cannot be used as active",rejected(lambda:native.service(inputs,"reader",TENANT).read(key,1,SCOPE)),True)
            observe(21,"M13 feedback candidate with raw source receipt and failed compensation",dict(key=key,state_revision=version,body=content,content_digest=doc["content_digest"],can_consume=False))
            with closing(sqlite3.connect(broker.path.as_uri()+"?mode=ro",uri=True)) as core, closing(sqlite3.connect(out/"broker-readback.sqlite")) as backup:
                core.backup(backup)
    verify("signed ordered steps",[x["step"] for x in trace],[f"RUN-{n:02d}" for n in range(1,22)])
    end=finish(NODE,permit)
    for name,data in (("trace",trace),("negative",negatives),("checks",checks),("permit",dict(start=permit,finish=end))):
        write(out/(name+".json"),data)
    write(out/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/core",issued_at=datetime.now(timezone.utc).isoformat(),
        components={Path(__file__).resolve().relative_to(ROOT).as_posix():digest(Path(__file__))},
        target="CASE-05",steps=len(trace),negative_branches=len(negatives),assertions=len(checks),
        raw={p.name:digest(p) for p in out.iterdir() if p.is_file()},limits="Single authorized SIM, synthetic order, local witness. Model input observed before inference."))
    print(NODE,len(trace),len(checks),digest(out/"manifest.json"))


def negative_controls(f,broker,q,valid,proof,result,verify):
    repeat=broker.submit(q,valid,proof)
    verify("exact duplicate reads original",repeat,"verified")
    verify("old approval cannot transfer to changed version",rejected(lambda:broker.submit(q|{"revision":8},valid,proof)),True)
    result["approval_replay"]=dict(repeat=repeat,mismatched_version="denied")
    stale=q|dict(intent="CASE-05-stale",revision=7,value=6)
    v=f["validated"](stale); p=f["approve"](stale,v)
    verify("current business version rejects old isolated approval",broker.submit(stale,v,p),"denied")
    result["TOCTOU"]=dict(intent=stale["intent"],state=broker.status(TENANT,stale["intent"])["state"])
    f["register"]("no-effect")
    req=f["request"]("no-effect");ref=f["validated"](req);sign=f["approve"](req,ref)
    saved=broker.source.submit
    class ReplyOnly(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
        def log_message(self,*args):
            pass
    with HTTPServer(("127.0.0.1",0),ReplyOnly) as server:
        received=[]
        def post(request, approval):
            with closing(HTTPConnection("127.0.0.1",server.server_port,timeout=10)) as http:
                http.request("POST","/local-ack",encoded({"request_sha256":pin(request)}))
                response=http.getresponse()
                received.append(response.status)
                response.read()
                return "accepted" if response.status==200 else "unknown_effect"
        worker=Thread(target=server.serve_forever,daemon=True)
        worker.start()
        broker.source.submit=post
        try:
            verify("success transport with no effect",broker.submit(req,ref,sign),"accepted")
            verify("actual loopback HTTP responder",received,[200])
            verify("no-effect transport receipt cannot become verified",broker.readback(TENANT,req["intent"])["state"],"accepted")
            verify("absent real source effect",source_evidence(f,req)["receipts"],[])
            result["transport_200_without_effect"]=dict(http_status=received[0],source=source_evidence(f,req))
        finally:
            broker.source.submit=saved
            server.shutdown()
            worker.join()
    rev=q|dict(intent="CASE-05-undo",operation="compensate",value=0,revision=8,compensates=q["intent"])
    validation=f["validated"](rev);foreign=f["approve"](rev,validation,tenant="site_west")
    rec=Reconciler(broker)
    outcome=rec.compensate(TENANT,q["intent"],rev,validation,foreign)
    verify("unapproved compensation",outcome,"compensation_failed")
    result["compensation_failed"]=dict(state=outcome,status=rec.status(TENANT,rev["intent"]))


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
