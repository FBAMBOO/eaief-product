"""Task Workspace backed by the same admitted M03 budget steps, reservations and recovery transitions."""
from hashlib import sha256
import json
import re

from eaief.ui import Stale


descriptor=dict(id="U01",title="Task workspace",columns={"stage":"Workflow stage","prompt":"Original request","scope":"Scope","question":"Awaiting clarification","proposal":"Requirement proposal","answer":"Clarification response"},
    actions={"create_task":"Create task","clarify_task":"Request clarification","propose_requirements":"Propose a requirement","cancel_task":"Cancel task","resume_task":"Reply and resume"},
    parameters={"create_task":{"prompt":"Original request","scope":"Task scope"},"clarify_task":{"question":"Clarification question"},
                "propose_requirements":{"proposal":"Requirement proposal"},"cancel_task":{},"resume_task":{"answer":"Clarification response"}})


class TaskView:
    descriptor=descriptor
    def __init__(self,ledger,tenant):
        self.ledger,self.tenant=ledger,tenant
        with ledger._tx() as (db,_):
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_tasks(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,
                owner TEXT NOT NULL,record TEXT NOT NULL,prompt TEXT NOT NULL,scope TEXT NOT NULL,
                proposal TEXT,answer TEXT,UNIQUE(tenant,owner,record))""")

    def _actor(self,p):
        if p["tenant"]!=self.tenant or p["role"] not in ("requester","analyst"):raise PermissionError()
        return p["actor"]

    def list(self,principal):
        actor=self._actor(principal)
        with self.ledger._tx() as (db,_):
            rows=db.execute("""SELECT w.record AS id,s.revision,s.state AS stage,
                CASE WHEN s.state='blocked' AND s.question IS NOT NULL THEN 'partial' ELSE s.state END AS state,w.prompt,w.scope,s.question,w.proposal,w.answer
                FROM workspace_tasks w JOIN steps s ON w.id=s.id WHERE w.tenant=? AND w.owner=? ORDER BY w.record""",(self.tenant,actor))
            return [dict(row) for row in rows]

    def events(self,principal,after):
        actor=self._actor(principal)
        with self.ledger._tx() as (db,_):
            return [dict(row) for row in db.execute("""SELECT e.rowid AS sequence,w.record AS id,e.state,e.revision,e.at AS timestamp
                FROM workspace_tasks w JOIN events e ON w.id=e.step WHERE w.tenant=? AND w.owner=? AND e.rowid>?
                ORDER BY e.rowid LIMIT 100""",(self.tenant,actor,after))]

    def execute(self,principal,operation,record_id,revision,parameters):
        actor=self._actor(principal)
        if principal["role"]!="requester":raise PermissionError()
        if (operation not in descriptor["actions"] or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}",record_id)
                or type(revision) is not int or revision<0 or set(parameters)!=set(descriptor["parameters"][operation])
                or not all(isinstance(v,str) and v.strip() and len(v)<=8192 for v in parameters.values())):raise ValueError("Invalid task command")
        key="workspace-"+sha256(json.dumps([self.tenant,actor,record_id]).encode()).hexdigest()
        with self.ledger._tx() as (db,now):
            previous=self.ledger._step(db,key)
            if (previous is None and revision!=0) or (previous and previous["revision"]!=revision):raise Stale()
            if operation=="create_task":
                if previous:raise Stale()
                if not db.execute("SELECT 1 FROM accounts WHERE unit='proposal_nodes'").fetchone():raise RuntimeError("Workflow quota unavailable")
                prompt=parameters["prompt"]
                db.execute("INSERT INTO workspace_tasks(id,tenant,owner,record,prompt,scope) VALUES(?,?,?,?,?,?)",
                    (key,self.tenant,actor,record_id,prompt,parameters["scope"]))
                db.execute("INSERT INTO steps(id,prompt_ref,needs,dependencies,actor) VALUES(?,?,?,?,?)",
                    (key,"sha256:"+sha256(prompt.encode()).hexdigest(),'{"proposal_nodes":1}','[]',actor))
                state="ready"
            else:
                if not previous:raise PermissionError()
                if previous["state"] in ("cancelled","completed","failed"):raise Stale()
                if operation=="clarify_task" and previous["state"]=="ready":
                    db.execute("UPDATE steps SET question=?,question_until=? WHERE id=?",(parameters["question"],now+86400,key))
                    state="blocked"
                elif operation=="propose_requirements" and previous["state"]=="ready":
                    db.execute("UPDATE workspace_tasks SET proposal=? WHERE id=?",(parameters["proposal"],key));state="ready"
                elif operation=="resume_task" and previous["state"]=="blocked" and previous["question"] and now<previous["question_until"]:
                    db.execute("UPDATE steps SET question=NULL,question_until=NULL WHERE id=?",(key,))
                    db.execute("UPDATE workspace_tasks SET answer=? WHERE id=?",(parameters["answer"],key));state="ready"
                elif operation=="cancel_task" and previous["state"] in ("ready","blocked"):
                    db.execute("INSERT OR IGNORE INTO cancel_requests VALUES(?,?,?,?)",(key,previous["revision"],previous["state"],now))
                    db.execute("UPDATE steps SET cancel=1 WHERE id=?",(key,))
                    self.ledger._release(db,key,False);state="cancelled"
                else:raise Stale()
            self.ledger._transition(db,key,state,operation,now)
            rev=self.ledger._step(db,key)["revision"]
        return dict(id=record_id,revision=rev,state=state)
