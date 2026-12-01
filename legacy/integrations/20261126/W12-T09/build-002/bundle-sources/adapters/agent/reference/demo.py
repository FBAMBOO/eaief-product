"""Explicit disposable project demo with real M02/M03/M04/M05/M07/M09/M11 services and a local receiver."""
from contextlib import closing,contextmanager,ExitStack
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from time import time

from . import FIELDS,OPS,ReferenceHost,credential_hash

ROOT=Path(__file__).resolve().parents[3]


@contextmanager
def demo(inputs,pg,directory,*,views=None):
    sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/execution"),str(ROOT/"tests/agent")]
    from broker_fixture import execution_fixture
    from workflow_fixture import prepare_checkpoint
    from receiver_fixture import receiver_fixture
    from eaief.execution import pin
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        execution=stack.enter_context(execution_fixture(inputs,pg,directory/"execution"))
        val=execution["val"]
        env,proposal=val["plan_env"],val["proposal"]
        workflow,renew,state=prepare_checkpoint(ROOT,env,proposal)
        broker=execution["client"]()
        execution["register"]("host-local-record")
        q=execution["request"]("host-local-record","registered-local-intent")
        from eaief.execution import adopt_demo_action
        draft=env["planner"].propose(env["context_ref"],"action",{"quantity":q["value"]})
        q=adopt_demo_action(execution,draft,q)
        verified=execution["validated"](q)
        if broker.submit(q,verified,execution["approve"](q,verified))!="accepted":raise RuntimeError("Local fixture was not accepted")
        broker.readback(q["tenant"],q["intent"])
        sink=stack.enter_context(receiver_fixture(ROOT,inputs,directory,execution,broker,q,state))
        origin=directory/"host-sessions.sqlite"
        with closing(sqlite3.connect(origin)) as db,db:
            db.executescript(Path(__file__).with_name("authority.sql").read_text("utf8"))
        tokens={name:secrets.token_urlsafe(32) for name in ("agent-one","agent-two")}
        profiles={}
        def enroll(actor,token,revision,profile=None,role=None):
            base=dict(context_ref=env["context_ref"],plan_ref=proposal["reference"],task=env["task"],gate_revision=1,intent=q["intent"],
                      intent_sha256=pin(q),operations=list(OPS) if actor=="agent-one" else ["project_context","resume_task","read_operation"],
                      fields=list(FIELDS) if actor=="agent-one" else ["checkpoint_revision","operation_state"],recipient="agent-two")
            body=profile or base
            with closing(sqlite3.connect(origin)) as db,db:
                db.execute("""INSERT INTO host_sessions VALUES(?,?,?,?,?,?,1,?) ON CONFLICT(tenant,actor) DO UPDATE SET
                    token_sha256=excluded.token_sha256,role=excluded.role,generation=excluded.generation,
                    expires=excluded.expires,enabled=1,profile=excluded.profile""",
                    (credential_hash(token),q["tenant"],actor,role or ("requester" if actor=="agent-one" else "analyst"),revision,int(time())+3600,json.dumps(body).encode()))
            profiles[actor]=body
        for actor,token in tokens.items():enroll(actor,token,1)
        host=ReferenceHost(origin,env["contexts"],env["planner"],workflow,broker,sink["port"],sink["grant"],views=views)
        yield dict(host=host,tokens=tokens,profiles=profiles,enroll=enroll,execution=execution,sink=sink,workflow=workflow,
                   renew=renew,state=state,env=env,proposal=proposal,origin=origin,request=q,directory=directory)
