"""Synthetic U01, M04 and M05 orchestration shared by the two read-only analysis scenarios."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import secrets
import sqlite3
from time import time

from adapters.agent.reference import ReferenceHost, credential_hash
from adapters.agent.reference.http import serve
from capability_fixture import encoded, item, pin
from eaief.context import ContextService
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView
from fixture import reference


def post_task(env, spec, home, profile):
    task,question=spec["id"],spec["steps"][0]["expected_artifact_or_state"]
    view=TaskView(env["budget"],"site_east")
    token=secrets.token_urlsafe(30)
    sessions=home/"sessions.sqlite"
    with closing(sqlite3.connect(sessions)) as db,db:
        db.executescript((Path(__file__).resolve().parents[3]/"adapters/agent/reference/authority.sql").read_text())
        db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(token),"site_east","analyst","requester",int(time())+1800,b'{"views":["U01"]}'))
    host=ReferenceHost(sessions,None,None,None,None,None,None)
    with host.session(token) as (_,session_actor,generation,_,_,_):
        actor=dict(session_actor)
    with serve(host,workspace=Workspace({"U01":view})) as server:
        def post(op,rev,params):
            status,raw,_=http(server["port"],token,"/api/views/U01",dict(operation=op,revision=rev,record_id=task,parameters=params))
            if status!=200:raise RuntimeError((op,status,raw))
            return json.loads(raw)["result"]
        accepted=post("create_task",0,dict(prompt=question,scope="isolated/"+task))
        row,=view.list(actor)
        assert row["id"]==task and row["prompt"]==question and not view.list(dict(actor,actor="other"))
        envelope=dict(task_id=task,tenant=actor["tenant"],principal_ref=actor["actor"],role_refs=[actor["role"]],environment="SIM",
                      session_ref=credential_hash(token),request_at=datetime.now(timezone.utc).isoformat(),original_prompt=row["prompt"],
                      authorization_context_ref="U01/current-delegation",trace_id=task,delegation_ref=None,producer_ref="M01")
        typed=dict(task_id=task,tenant=actor["tenant"],revision=1,goal=row["prompt"],capabilities=[spec["capability"]],
                   scope=dict(domains=[row["scope"]],environment="SIM",purpose="analysis",resource_ids=list(profile["sources"]),
                              data_classes=["internal"],constraints=["current reader grant","read only"]),
                   criteria=[spec["expected_final"]],ambiguities=["out-of-scope enterprise use"],risk="unknown",
                   template_version="signed/F11",parent_task_ref=None,producer_ref="M01")
        registry=env["authority"]["catalog"].registry
        registry._check("RequestEnvelope",envelope)
        registry._check("TaskSpecification",typed)
        updated=post("propose_requirements",accepted["revision"],dict(proposal=encoded(dict(task=typed,profile=profile)).decode()))
        with closing(sqlite3.connect(view.ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
            original,proposal=db.execute("SELECT prompt,proposal FROM workspace_tasks WHERE tenant=? AND owner=? AND record=?",
                                         (actor["tenant"],actor["actor"],task)).fetchone()
        assert original==question and json.loads(proposal)==dict(task=typed,profile=profile)
        return dict(original=original,envelope=envelope,task=typed,profile=profile,creation=accepted,update=updated,session_generation=generation)


def gated(env, spec, requirement, evidence):
    import gate
    import run as profiles
    a=env["authority"]; db=a["gate_db"]
    task=spec["id"]
    original=json.loads(db.execute("SELECT document FROM task_specs WHERE task=? AND stage='G2'",(task,)).fetchone()[0])
    bind=gate.Binding(**original["binding"])
    origin=profiles.fixture([spec["capability"]],"G2",dict.fromkeys(gate.DIMENSIONS,3),bind)
    doc={k:v for k,v in origin.items() if k not in ("binding","registry")}|dict(binding=asdict(bind))
    missing=deepcopy(doc)
    del missing["evidence"][requirement]
    def publish(body):
        db.execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G2'",(encoded(body).decode(),task))
        return a["gate"].evaluate(task,"G2")
    blocked=publish(missing)
    assert blocked["decision"]=="Blocked" and requirement in {v["requirement"] for v in blocked["gaps"]}
    for proof in doc["evidence"][requirement]:
        proof.update(id="native:"+pin(evidence),root="sha256:"+pin(evidence))
    ready=publish(doc)
    assert ready["decision"]=="Ready"
    return blocked,ready


class CaseContext(ContextService):
    """Resolve the task's registered gap records and business policy when reopening its context."""
    def _state(self,task,strategy):
        self.check_sources()
        grant,auth,docs,semantic=super()._state(task,strategy)
        selected,=(json.loads(d["text"]) for d in docs if d["kind"]=="case-evidence")
        if selected["task"]!=task or selected["acl_epoch"]!=grant["epoch"]:
            raise PermissionError("Stale case evidence")
        for ref in selected["initial_gap_refs"]:
            record=self.catalog.registry.resolve(ref)
            if record["gap"]["task_id"]!=task or record["receipt_id"]!=selected["initial_gate"]:
                raise PermissionError("Unrelated registered gap")
        return grant,auth,docs,semantic

    def _formal(self,task,strategy,grant,auth,docs,semantic,revision):
        package=super()._formal(task,strategy,grant,auth,docs,semantic,revision)
        evidence,=(json.loads(d["text"]) for d in docs if d["kind"]=="case-evidence")
        package["policy_epoch"]=evidence["business_policy"]
        package["unresolved_gap_refs"]=evidence["initial_gap_refs"] if evidence["phase"]=="initial" else []
        self.catalog.registry._check("ContextPackage",package)
        return package


class ContextTrial:
    def __init__(self,env,spec,home,model,blocked,check_sources):
        self.auth=env["authority"]; self.task=spec["id"]; self.spec=spec
        self.question=spec["steps"][0]["expected_artifact_or_state"]
        self.service=CaseContext(self.auth["catalog"],self.auth["gate"],home/"case-context.sqlite",model.tokenize,self.auth["resolve_credential"])
        self.service.check_sources=check_sources
        self.refs=[]; self.gate=blocked["receipt_id"]; self.rev=0
        registry=self.auth["catalog"].registry
        with closing(sqlite3.connect(registry.uri+"?mode=rw",uri=True)) as db,db:
            for row in blocked["gaps"]:
                b=blocked["binding"]
                gap=dict(tenant=b["tenant"],id=pin([self.gate,row["requirement"]]),task_id=self.task,requirement_id=row["requirement"],
                         reason=row["reason"],blocking=True,impact=row["impact"],risk=str(row["risk"]),owner=row["owner"],
                         resolution=row["resolution"],state="open",stage=b["stage"],scope=dict(domains=[b["scope"]],purpose=b["purpose"],
                         environment="SIM",data_classes=["internal"],resource_ids=[self.task],constraints=["read only"]),
                         profile_revision=1,revision=blocked["source_revision"],producer_ref="M04")
                registry._check("Gap",gap)
                self.refs.append(reference(db,b["tenant"],"gap",gap["id"],gap["revision"],[b["subject"]],gap=gap,receipt_id=self.gate))
        self.model=model

    def capture(self,phase,facts):
        self.rev+=1
        task=self.task; auth=self.auth; entity=task+"/case-evidence"; grant=auth["grants"][task]
        evidence=dict(task=task,acl_epoch=grant["epoch"],business_policy=self.spec["context_v1"]["policy_epoch"],
                      initial_gate=self.gate,initial_gap_refs=self.refs,phase=phase,facts=facts)
        auth["item"](task,entity,dict(item(task,"case-evidence",evidence),tenant="site_east"),revision=self.rev)
        auth["grant"](task,self.rev+1,dict(question=self.question,prompt_suffix="",entities=[*grant["entities"],entity],
                                           token_budget=8192,required=["plan-profile","case-evidence"]))
        ref=self.service.prepare(task,self.question,"full")
        packet=self.service.reopen(ref)
        receipt=self.service.deliver(ref); received=auth["receiver"][-1]
        assert received["sha256"]==receipt["body_sha256"] and received["body"]["prompt"]==self.model.tokenize(packet["prompt"])
        assert packet["context"]["policy_epoch"]==evidence["business_policy"]
        assert packet["context"]["unresolved_gap_refs"]==(self.refs if phase=="initial" else [])
        contracts=[json.loads(d["text"])["contract"] for d in packet["documents"] if d["kind"].startswith("capability-")]
        assert len(contracts)==4
        return dict(reference=ref,context=packet["context"],evidence=evidence,tools=contracts,receipt=receipt,receiver=received)
