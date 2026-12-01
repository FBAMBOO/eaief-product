"""Current operator view over durable local conditional execution and reconciliation."""
from contextlib import closing
import sqlite3

from eaief.execution import pin
from eaief.reconciliation import Reconciler
from eaief.ui import Stale


descriptor=dict(id="U07",title="Execution and recovery",modes=["list","detail"],columns={
    "id":"Operation ID","state":"Execution status","target":"Source target","owner":"Assignee","pending_since_at":"Pending verification since","observed_age_seconds":"Seconds pending at last check",
    "source_sha256":"Source digest","source_state":"Source execution status","attention":"Pending","revision":"Record version","outcome":"Outcome","linked_intent":"Independent approval intent"},
    actions={"reconcile_execution":"Verify source again","request_compensation":"Request approval for a compensating action","cancel_task":"Request cancellation"})
descriptor["parameters"]={operation:{} for operation in descriptor["actions"]}


class RecoveryView:
    descriptor=descriptor
    def __init__(self,broker_for,commands,workflow_step):
        self.broker_for=broker_for
        self.commands=commands
        self.workflow_step=workflow_step
        with closing(sqlite3.connect(commands)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_view_commands(seq INTEGER PRIMARY KEY,
                tenant TEXT,intent TEXT,actor TEXT,operation TEXT,source_revision INTEGER,result TEXT,linked_intent TEXT,
                UNIQUE(tenant,intent,operation,source_revision))""")

    def _service(self,p):
        if p["role"]!="operator":raise PermissionError("Current operator role required")
        br=self.broker_for(p["tenant"],p["actor"])
        if br.source.identity(p["tenant"])!=p["actor"]:raise PermissionError("Different native operator")
        return Reconciler(br)

    def _row(self,rec,db,p,key):
        status=rec.status(p["tenant"],key)
        count=db.execute("SELECT COUNT(*) FROM recovery_view_commands WHERE tenant=? AND intent=?",(p["tenant"],key)).fetchone()[0]
        pending={"unknown_effect":"Outcome unknown; verify against the source","partial_effect":"Partial effect; manual verification required",
                 "compensation_failed":"Compensation failed; manual action required","in_flight":"Processing; awaiting source confirmation"}
        state=status["state"]
        since=None
        for event in status["phases"]:
            if event["state"] in pending:
                if since is None:since=event["at"]
            else:since=None
        return dict(id=key,revision=status["revision"]+count,state="partial" if state=="partial_effect" else state,source_state=state,target=status["target"],owner=status["owner"],
                    pending_since_at=since,observed_age_seconds=0 if since is None else status["phases"][-1]["at"]-since,
                    source_sha256=status["source_sha256"],attention=pending.get(status["state"],""))

    def list(self,principal):
        rec=self._service(principal)
        with closing(sqlite3.connect(rec.broker.path)) as source,closing(sqlite3.connect(self.commands)) as db:
            keys=source.execute("SELECT intent FROM recovery_cases WHERE tenant=? AND owner=? ORDER BY intent",(principal["tenant"],principal["actor"])).fetchall()
            rows=[]
            for (key,) in keys:
                try:rows.append(self._row(rec,db,principal,key))
                except PermissionError:continue
            return rows

    def execute(self,principal,operation,record_id,revision,parameters):
        if operation not in descriptor["actions"] or type(revision) is not int or parameters:
            raise ValueError("Only the listed scoped operation on this revision is supported")
        rec=self._service(principal)
        t=principal["tenant"]
        with closing(sqlite3.connect(self.commands,timeout=12)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(rec,db,principal,record_id)
            if row["revision"]!=revision:raise Stale("Reload the current operation")
            linked=None
            if operation=="reconcile_execution":
                result=rec.reconcile(t,record_id)
            else:
                with rec.transaction() as core:
                    q,case=rec._load(core,t,record_id)
                    if operation=="cancel_task":
                        if case[2] not in ("prepared","proved_absent","in_flight","unknown_effect","partial_effect"):
                            raise ValueError("Operation has already reached a terminal state")
                        worker,step=self.workflow_step(t,principal["actor"],record_id)
                        task_status=worker.cancel_or_expire(step,cancel=True)
                        if task_status is False:raise Stale("Workflow step no longer accepts cancellation")
                        result="workflow_"+task_status
                        if case[2] in ("in_flight","unknown_effect","partial_effect"):
                            result+="_pending_source_readback"
                    elif case[2] not in ("verified","partial_effect") or q["operation"]!="set_quantity":
                        raise ValueError("Reconcile the original source effect before requesting compensation")
                if operation=="request_compensation":
                    with rec.broker.source.observe() as native:
                        effect=native.execute("SELECT request_sha256,before_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s AND id=%s",
                                (t,record_id,q["target"])).fetchone()
                    if not effect or effect[0]!=pin(q):raise ValueError("No matching original source receipt")
                    linked="comp-"+pin(dict(tenant=t,intent=record_id,source=effect[0]))[:40]
                    comp=dict(q,intent=linked,operation="compensate",value=effect[1],revision=effect[2],compensates=record_id)
                    stage=rec.prepare(comp)
                    result="awaiting_separate_approval" if stage in ("prepared","proved_absent") else stage
            db.execute("INSERT INTO recovery_view_commands(tenant,intent,actor,operation,source_revision,result,linked_intent) VALUES(?,?,?,?,?,?,?)",
                      (t,record_id,principal["actor"],operation,revision,result,linked))
            return dict(self._row(rec,db,principal,record_id),outcome=result,linked_intent=linked)

