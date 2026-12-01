"""Provision a real, disposable core checkpoint tied to the nominated current M07 plan."""
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from psycopg import sql
from psycopg.types.json import Jsonb
from eaief.audit import AuditPort
from eaief.workflow import ShortWorkflow


def prepare_checkpoint(root,env,proposal):
    a=env["authority"]
    db=a["db"]
    for migration in ("audit/001_transactional_events.sql","workflow/001_short_task.sql"):
        db.execute((root/"src/eaief"/migration).read_text("utf8"))
    # The scoped catalog already authenticated its own connection. The workflow opens a fresh one
    # using a newly assigned disposable password; no original or external login is needed.
    tenant=proposal["reference"]["tenant"]
    new_secret=secrets.token_urlsafe(32)
    db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(tenant),sql.Literal(new_secret)))
    source=env["authority"]["catalog"].ref["id"]
    task=env["task"]
    gate=dict(task_id=task,task_revision=1,step_id="one",plan_sha256=proposal["digest"],budget=1,permit=True,
              dependencies_valid=True,scope="local-short-marker")
    def update(version,**changes):
        db.execute("INSERT INTO eaief_workflow.permit VALUES(%s,%s,%s,%s,%s)",
                   (tenant,task,source,version,Jsonb(dict(gate,**changes))))
    update(1)
    port=AuditPort(db.info.port,db.info.dbname,tenant,new_secret)
    wf=ShortWorkflow(port,source,Ed25519PrivateKey.generate().public_key())
    state=wf.apply(task_id=task,command_id="create",action="create",revision=0,fence=0,gate_revision=1)
    for action in ("scope","enrich","plan","ready"):
        state=wf.apply(task_id=task,command_id=action,action=action,revision=state["revision"],fence=state["fence"],gate_revision=1)
    return wf,update,state
