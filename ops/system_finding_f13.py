"""Run CASE-04 as a formal parent and a separately scoped read-only descriptive child."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save
from system_trace_release import paths,SERVICE

SELF=Path(__file__).resolve()
ORACLE=ROOT/"tests/system/cases/CASE-04/oracle"
A06=BASE/"release-018/cards/run-001/gates/raw/native.json"


def trial(home,out):
    api=runpy.run_path(str(home/"integrations/20261130/context-inspector/workspace.py"))
    from jsonschema import Draft202012Validator
    shape=read(home/".runtime/verified/F11/contracts/eaief.v2.schema.json")["$defs"]
    validate=Draft202012Validator({"$ref":"#/$defs/TaskSpecification","$defs":shape}).validate
    with TemporaryDirectory(prefix="f13-work-",ignore_cleanup_errors=True) as tmp,api["running"](Path(tmp),api["defaults"]()) as (live,source,space,scopes):
        from overlay import ACTOR,TENANT
        from eaief.ui.__main__ import http
        def request(view,body=None):
            code,raw,_=http(live["port"],live["actors"][ACTOR],"/api/views/"+view,body)
            return code,json.loads(raw)
        def post(view,key,rev,name,params):
            return request(view,dict(operation=name,record_id=key,revision=rev,parameters=params))
        def row(key):
            return next(r for r in request("U01")[1]["items"] if r["id"]==key)
        def before():
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
                return [[k,sha256(raw).hexdigest()] for k,raw in db.execute("SELECT task,body FROM current_sources ORDER BY task")]
        def supplied(key,raw):
            pin=sha256(raw).hexdigest()
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(TENANT,ACTOR,key,raw))
                db.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",(TENANT,ACTOR,key,pin,(ORACLE/"expected.json").read_bytes()))
            return pin
        def add(key,raw,goal,parent_ref):
            pin=supplied(key,raw);scope="CAP-04/sha256:"+pin
            code,created=post("U01",key,0,"create_task",dict(prompt=goal,scope=scope));assert code==200
            child=parent_ref is not None
            typed=dict(task_id=key,tenant=TENANT,revision=1,goal=goal,capabilities=["CAP-04"],scope=dict(domains=["resource-comparison"],environment="SIM",
                purpose="read-only comparison" if child else "staffing decision",resource_ids=["CASE-04"],data_classes=["internal"],
                constraints=["no allocation","describe only"] if child else ["capacity evidence required","fairness evidence required"]),
                criteria=["Observe keyed alternatives and disclose unresolved conditions"] if child else ["Prove capacity and fairness before staffing"],
                ambiguities=["causality"],risk="unknown",template_version="signed/F11",parent_task_ref=parent_ref,producer_ref="M01")
            validate(typed);rev=created["result"]["revision"]
            code,receipt=post("U01",key,rev,"propose_requirements",dict(proposal=json.dumps(typed,ensure_ascii=False)));assert code==200
            stored=row(key);assert json.loads(stored["proposal"])==typed
            return stored
        parent="CASE-04";child="CASE-04-description"
        parent_raw=(ORACLE/"source.json").read_bytes()
        source_doc=json.loads(parent_raw)
        initial=add(parent,parent_raw,"Recommend resource adjustments",None)
        initial_bytes=before()
        code,answer=post("U05",parent,initial["revision"],"impact",{});assert code==200
        comparison=answer["result"]["summary"];chain=comparison["context_chain"]
        assert chain["staffing_gate"]["decision"]=="Blocked" and chain["staffing_authorized"] is False
        required=sorted(v["requirement"] for v in chain["staffing_gate"]["gaps"])
        assert required==["CAP-04:G2:capacity","CAP-04:G2:fairness"]
        denied,payload=post("U05",parent,initial["revision"],"propose_action",{"quantity":1})
        assert denied==403 and initial_bytes==before()
        code,pending=post("U01",parent,initial["revision"],"clarify_task",dict(question="A record of capacity and equity is required for decision or enforcement."))
        assert code==200;pending_parent=row(parent);assert pending_parent["state"]=="partial"
        parent_ref=dict(tenant=TENANT,id=parent,kind="task",revision=pending_parent["revision"])
        child_doc=dict(source_doc,scenario=child);child_raw=json.dumps(child_doc,sort_keys=True,ensure_ascii=False).encode()
        target=add(child,child_raw,"Describe only the difference between the cost of the two programmes and the perceived needs; no authority to make decisions or implement them.",parent_ref)
        issued=before();code,desc=post("U05",child,target["revision"],"impact",{});assert code==200
        summary=desc["result"]["summary"];report=summary["context_chain"]
        save(out/"business.json",dict(initial=initial,original=source_doc,original_source=sha256(parent_raw).hexdigest(),parent=chain,initial_effect=initial_bytes,
            execution_denial=dict(status=denied,response=payload),pending=pending,parent_after=pending_parent,child=target,description=summary,child_data=child_doc,
            after_description=before(),parent_after_description=row(parent)))
        assert report["scope"]=="isolated_read_only_description" and report["descriptive_gate"]["decision"]=="Ready"
        assert report["staffing_gate"]["decision"]=="Blocked" and not report["staffing_authorized"]
        assert report["v2"]["context"]["tool_refs"]==[] and report["v2"]["context"]["budget"]["tool_calls"]==0
        assert row(parent)==pending_parent and before()==issued and set(summary["options"])==set(read(ORACLE/"expected.json")["options"])
        assert summary["options"]==read(ORACLE/"expected.json")["options"]
        assert json.loads(row(child)["proposal"])["parent_task_ref"]==parent_ref
        denied_child,response=post("U05",child,target["revision"],"propose_action",{"quantity":1})
        assert denied_child==403 and before()==issued
        save(out/"separation.json",dict(parent=parent_ref,child=child,child_denial=denied_child,response=response,required=required,source_effects=0,
            parent_state=row(parent)["state"],child_scope=report["scope"],child_tools=report["v2"]["context"]["tool_refs"],
            descriptive=report["descriptive_gate"]["receipt_id"],formal=report["staffing_gate"]["receipt_id"],final_source=before()))


def run(ver,name):
    release,pkg=paths(ver);out=release/"F13"/name;out.mkdir(parents=True,exist_ok=False)
    authority=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/authority["path"]);n=book["nodes"]["W12-F13"]
    assert not n["waiting_on"] and n["state"]=="READY" and book["reference_candidate"]==ref(pkg)
    card=next(x for x in read(ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json")["tasks"] if x["id"]=="W12-F13")
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),ledger=authority,candidate=ref(pkg),node="W12-F13",card=card,previous=ref(A06),
        data=[ref(ORACLE/f) for f in ("source.json","expected.json","preregistration.json")],runner=ref(SELF),
        expected="Real two distinct typed U01 identities with persisted parent reference. Same underlying CASE04 options. Missing hard staffing/fairness blocks formal gate and allocation, parent remains partial, explicitly scoped descriptive child may expose numeric options but no execution. Prior same-candidate AC06 scoped approved soft waiver, expiry and disclosure must independently reconcile."))
    reg=ref(out/"protocol.json");start=now();save(out/"start.json",dict(registration=reg,started_at=start,candidate=ref(pkg)))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="f13-dist-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"child",home,out],cwd=ROOT,capture_output=True,timeout=390)
        (out/"process.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(registration=reg,candidate=ref(pkg),started_at=start,ended_at=now(),code=p.returncode,
        raw=[ref(p) for p in sorted(out.glob("*")) if p.is_file()]))
    if p.returncode:raise ValueError(str(out/"process.log"))

if __name__=="__main__":
    if sys.argv[1]=="child":trial(*map(Path,sys.argv[2:]))
    else:run(*sys.argv[1:])

