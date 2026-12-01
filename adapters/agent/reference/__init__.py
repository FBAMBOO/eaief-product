"""A current-epoch reference host for two authenticated local agents and typed read-only views."""
from contextlib import closing,contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import time

import rfc8785


OPS=("project_context","handoff_task","resume_task","read_operation")
FIELDS=("checkpoint_revision","task_state","step_state","operation_state","plan_kind")


def require(test,reason):
    if not test:raise ValueError(reason)


def credential_hash(value):
    if not isinstance(value,str) or not 12<=len(value)<=512:raise PermissionError("No current host credential")
    return sha256(value.encode()).hexdigest()


class ReferenceHost:
    def __init__(self,sessions_path,contexts,planner,workflow,broker,delivery,grant,*,views=None):
        self.sessions=Path(sessions_path).resolve().as_uri()+"?mode=rw"
        self.contexts,self.planner,self.workflow=contexts,planner,workflow
        self.broker,self.delivery,self.grant=broker,delivery,grant
        self.views=dict(views or {})

    @contextmanager
    def session(self,token):
        identity=credential_hash(token)
        with closing(sqlite3.connect(self.sessions,uri=True,timeout=8)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT tenant,actor,role,generation,expires,profile FROM host_sessions WHERE token_sha256=? AND enabled=1",
                           (identity,)).fetchone()
            if not row or row[4]<=int(time()):raise PermissionError("Session expired or withdrawn")
            principal=dict(tenant=row[0],actor=row[1],role=row[2])
            yield db,principal,row[3],row[4],json.loads(row[5]),identity

    def capabilities(self,token,transport):
        with self.session(token) as (db,principal,epoch,_,profile,identity):
            measured={r[0] for r in db.execute("SELECT operation FROM host_probes WHERE token_sha256=? AND generation=? AND transport=?",
                                                (identity,epoch,transport))}
            try:self._projection(principal,profile)
            except (ValueError,PermissionError):measured.clear()
            if "handoff_task" in measured:
                try:self._recipient(db,principal,profile,profile.get("recipient"))
                except PermissionError:measured.discard("handoff_task")
                with self.delivery.connect() as peek:
                    current=peek.execute("""SELECT boundary,purpose,resource,revision,policy_epoch,source_epoch,audience,allowed_fields
                       FROM pep_grant WHERE tenant=%s AND subject=%s AND enabled AND expires_at>clock_timestamp() ORDER BY boundary""",
                       (principal["tenant"],self.delivery.subject)).fetchall()
                if [list(r) for r in current]!=[[side,self.grant.purpose,self.grant.resource,self.grant.revision,
                    self.grant.policy_epoch,self.grant.source_epoch,audience,["approved_value"]] for side,audience in (("egress","SIM-model"),("source","SIM-source"))]:
                    measured.discard("handoff_task")
            return dict(version="reference/1",generation=epoch,principal=principal,mode="C1",usage="unobservable",
                        operations={op:("available" if op in measured else "unmeasured") for op in OPS if op in profile["operations"]})

    @staticmethod
    def _recipient(db,principal,profile,recipient):
        if not recipient or recipient!=profile.get("recipient"):raise PermissionError("Handoff recipient unavailable")
        target=db.execute("SELECT generation,expires,profile FROM host_sessions WHERE tenant=? AND actor=? AND enabled=1",
                          (principal["tenant"],recipient)).fetchone()
        if not target or target[1]<=int(time()):raise PermissionError("Recipient authorization unavailable")
        dest=json.loads(target[2])
        if (not all(dest.get(k)==profile.get(k) for k in ("task","plan_ref","context_ref","intent","intent_sha256","gate_revision"))
            or "project_context" not in dest["operations"] or "checkpoint_revision" not in dest["fields"]):
            raise PermissionError("Recipient does not share the registered task projection")
        return target[0]

    def _projection(self,principal,p):
        context=self.contexts.reopen(p["context_ref"])
        plan=self.planner.reopen(p["plan_ref"])
        state=self.workflow.resume(p["task"],p["gate_revision"])
        operation=self.broker.status(principal["tenant"],p["intent"])
        if (not operation or operation["source_sha256"]!=p["intent_sha256"] or state["task_id"]!=p["task"]
            or state["plan_sha256"]!=plan["digest"] or plan["plan"]["task_id"]!=p["task"]
            or context["context"]["task_id"]!=p["task"] or context["context"]["tenant"]!=principal["tenant"]
            or p["plan_ref"]["tenant"]!=principal["tenant"]):
            raise PermissionError("Authoritative task, plan, context or operation unavailable")
        return dict(checkpoint_revision=state["revision"],task_state=state["task"],step_state=state["step"],
                    operation_state=operation["state"],plan_kind=plan["kind"])

    def call(self,token,op,body,*,transport="http"):
        require(transport in ("http","mcp"),"Unknown registered transport")
        require(isinstance(op,str) and op in OPS and isinstance(body,dict),"Unregistered operation")
        expected={"generation","fields"}|({"recipient","key"} if op=="handoff_task" else set())
        require(set(body)==expected and type(body["generation"]) is int and isinstance(body["fields"],list)
                and 0<len(body["fields"])<=len(FIELDS) and all(isinstance(x,str) and x in FIELDS for x in body["fields"])
                and len(set(body["fields"]))==len(body["fields"]),"Invalid request")
        with self.session(token) as (db,principal,epoch,expires,profile,identity):
            if (body["generation"]!=epoch or op not in profile["operations"]
                or not set(body["fields"])<=set(profile["fields"])):
                raise PermissionError("Operation, projection or generation unavailable")
            fields=body["fields"]
            values=self._projection(principal,profile)
            if expires<=int(time()):raise PermissionError("Host authorization expired while reopening")
            if op=="read_operation" and fields!=["operation_state"]:raise PermissionError("Only the current operation state is delegated")
            if op=="handoff_task":
                recipient=body["recipient"]
                if recipient!=profile.get("recipient") or fields!=["checkpoint_revision"]:raise PermissionError("Handoff intersection unavailable")
                target_epoch=self._recipient(db,principal,profile,recipient)
                require(isinstance(body["key"],str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}",body["key"]),"Invalid delivery key")
                require(self.grant.tenant==principal["tenant"] and self.grant.operation_id==profile["intent"] and
                        self.grant.resource=="checkpoint-"+str(values["checkpoint_revision"]),"No approved native checkpoint")
                dispatch_id=sha256(rfc8785.dumps([principal,epoch,recipient,target_epoch,body["key"],profile["task"],self.grant.resource])).hexdigest()
                status=self.delivery.deliver(self.grant,dispatch_id)
                packet=dict(status=status,delivery_id=dispatch_id)
            else:
                status="observed"
                packet=dict(status=status,projection={f:values[f] for f in fields})
            db.execute("INSERT INTO host_audit(token_sha256,generation,operation,transport,outcome,at) VALUES(?,?,?,?,?,?)",
                       (identity,epoch,op,transport,status,int(time())))
            if status in ("observed","sent"):
                db.execute("INSERT OR IGNORE INTO host_probes VALUES(?,?,?,?)",(identity,epoch,op,transport))
            return packet
