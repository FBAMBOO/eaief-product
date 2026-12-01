"""Single-step, single-operation local workflow using the approved PostgreSQL and audit ports."""
import hashlib
import re

from cryptography.exceptions import InvalidSignature
from psycopg.types.json import Jsonb
import rfc8785


def digest(value):
    return hashlib.sha256(rfc8785.dumps(value)).hexdigest()


class ShortWorkflow:
    """A trusted worker binds one tenant login, local gate source and receiver key on construction."""
    def __init__(self, audit_port, gate_source, receipt_key):
        self._port = audit_port
        self._source = gate_source
        self._key = receipt_key

    def resume(self, task_id, gate_revision):
        """Reopen the latest authorized checkpoint after losing a worker's local state."""
        return self.apply(task_id=task_id,command_id="read",action="read_checkpoint",
                          revision=0,fence=0,gate_revision=gate_revision)

    def apply(self, *, task_id, command_id, action, revision, fence, gate_revision):
        if any(not isinstance(k,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", k)
               for k in (task_id,command_id)):
            raise ValueError("Invalid task or command identity")
        if any(type(i) is not int or not 0 <= i < 2**53 for i in (revision,fence,gate_revision)):
            raise ValueError("Invalid workflow revision or fence")
        requested = dict(task_id=task_id, action=action, revision=revision, fence=fence)
        request_pin = digest(requested)
        with self._port._connection("eaief_store_client") as db:
            tenant = db.execute("SELECT session_user").fetchone()[0]
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",(tenant+"/"+task_id,))
            row = db.execute("""SELECT revision,payload FROM eaief_workflow.permit
                  WHERE tenant=session_user AND task_id=%s AND source_key=%s ORDER BY revision DESC LIMIT 1""",
                             (task_id,self._source)).fetchone()
            if row is None or row[0] != gate_revision:
                raise PermissionError("Missing or obsolete source gate")
            gate = row[1]
            if (gate.get("task_id") != task_id or gate.get("permit") is not True or
                    gate.get("dependencies_valid") is not True or gate.get("scope") != "local-short-marker" or
                    type(gate.get("budget")) is not int or gate["budget"] < 0 or
                    type(gate.get("task_revision")) is not int or gate["task_revision"] < 1 or
                    not isinstance(gate.get("step_id"),str) or not gate["step_id"] or
                    not isinstance(gate.get("plan_sha256"),str) or not re.fullmatch("[0-9a-f]{64}",gate["plan_sha256"])):
                raise PermissionError("Source gate does not authorize this short operation")
            identity = {k:gate[k] for k in ("task_id","task_revision","step_id","plan_sha256")}
            previous = db.execute("""SELECT state FROM eaief_workflow.checkpoint WHERE tenant=session_user AND task_id=%s
                                  ORDER BY revision DESC LIMIT 1""",(task_id,)).fetchone()
            if action=="read_checkpoint":
                if previous is None or any(previous[0][k]!=v for k,v in identity.items()):
                    raise ValueError("No checkpoint for this authorized identity")
                return previous[0]
            existing = db.execute("""SELECT request_sha256,state FROM eaief_workflow.checkpoint
                                    WHERE tenant=session_user AND command_id=%s""",(command_id,)).fetchone()
            if existing:
                historical_pin = digest(dict(requested,gate_revision=existing[1]["gate_revision"]))
                if existing[0] not in (request_pin,historical_pin) or any(existing[1][k]!=v for k,v in identity.items()):
                    raise ValueError("Command identity already has a different binding")
                return existing[1]
            event_id = "short-"+digest([tenant,task_id,command_id])
            if previous is None:
                if (action,revision,fence) != ("create",0,0):
                    raise ValueError("Task has no initial revision")
                state = dict(identity,task="received",step="planned",operation="queued",fence=1,spent=0,
                             operation_key=digest([tenant,identity]),submitted_event=None)
            else:
                state = dict(previous[0])
                if (state["revision"] != revision or state["fence"] != fence or
                        any(state[k]!=v for k,v in identity.items()) or state["task"]=="completed"):
                    raise ValueError("Stale revision, identity, terminal task or worker fence")
                self._advance(db,state,action,gate,event_id,tenant)
            state.update(revision=revision+1,gate_revision=gate_revision)
            marker = dict(event="short_workflow", command=command_id, checkpoint=state)
            audit_digest = digest({"source":self._source,"marker":marker})
            db.execute("INSERT INTO eaief_audit.marker(event_id,source_key,body,digest) VALUES(%s,%s,%s,%s)",
                       (event_id,self._source,Jsonb(marker),audit_digest))
            if db.execute("SELECT eaief_audit.has_intent(%s,%s)",(event_id,audit_digest)).fetchone() != (True,):
                raise RuntimeError("No matching transactional audit intent")
            db.execute("""INSERT INTO eaief_workflow.checkpoint(task_id,revision,command_id,source_key,
                        request_sha256,event_id,state) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                       (task_id,revision+1,command_id,self._source,request_pin,event_id,Jsonb(state)))
            return state

    def _advance(self,db,state,action,gate,event_id,tenant):
        task,step,op = state["task"],state["step"],state["operation"]
        if action=="acquire":
            state["fence"]+=1
        elif action=="scope" and task=="received":
            state["task"]="scoped"
        elif action=="enrich" and task=="scoped":
            state["task"]="enriching"
        elif action=="plan" and task=="enriching":
            state["task"]="planning"
        elif action=="ready" and (task,step)==("planning","planned"):
            state["step"]="ready"
        elif action=="submit" and (task,step,op)==("planning","ready","queued") and state["spent"]<gate["budget"]:
            state.update(task="executing",step="running",operation="submitted",submitted_event=event_id,spent=state["spent"]+1)
        elif action=="mark_unknown" and op=="submitted":
            state.update(task="reconciling",step="reconciling",operation="unknown_effect")
        elif action=="reconcile" and op=="unknown_effect":
            state["operation"]="reconciling"
        elif action in ("observe","complete") and (
                action=="observe" and op in ("submitted","reconciling") or action=="complete" and op=="business_completed"):
            original = db.execute("SELECT digest,signature FROM eaief_workflow.receipt(%s)",
                                  (state["submitted_event"],)).fetchone()
            if not original:
                raise ValueError("Waiting for the independently reconciled effect")
            proof = {"tenant":tenant,"event_id":state["submitted_event"],"digest":original[0]}
            try:
                self._key.verify(bytes.fromhex(original[1]),rfc8785.dumps(proof))
            except (InvalidSignature,ValueError) as error:
                raise ValueError("No matching independent receipt") from error
            if action=="observe":
                state.update(task="validating",step="validating",operation="business_completed")
            else:
                state.update(task="completed",step="completed",operation="verified")
        else:
            raise ValueError("Unsupported short-path transition or no remaining budget")
