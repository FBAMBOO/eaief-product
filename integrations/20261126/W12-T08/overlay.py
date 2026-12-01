"""Compose the exact approved read-only comparison with the existing plan view in an isolated workspace."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import secrets
import sqlite3

from adapters.agent.reference.http import serve
from eaief.ui.__main__ import http
from resource_candidate import ResourceDecisionView

ACTOR = "resource-requester"
TENANT = "site_east"
SAMPLE = "capacity-morning"


class CombinedReview:
    def __init__(self, plans, resources):
        self.plans = plans
        self.resources = resources
        self.descriptor = dict(plans.descriptor,
            columns=plans.descriptor["columns"] | {"scope":"fixed source"},
            actions=plans.descriptor["actions"] | {"impact":"View planned impacts or comparison resource options"},
            parameters=plans.descriptor["parameters"] | {"impact":{}})

    def delegate(self, principal):
        if principal == {"actor":ACTOR, "tenant":TENANT, "role":"requester"}:
            return self.resources
        return self.plans

    def list(self, principal):
        return self.delegate(principal).list(principal)

    def execute(self, principal, operation, record_id, revision, parameters):
        return self.delegate(principal).execute(principal, operation, record_id, revision, parameters)


def provisions(source_db, sample):
    with closing(sqlite3.connect(source_db)) as db, db:
        db.execute("""CREATE TABLE current_sources(tenant TEXT NOT NULL,actor TEXT NOT NULL,task TEXT NOT NULL,
            enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),body BLOB NOT NULL,PRIMARY KEY(tenant,actor,task)) STRICT""")
        db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(TENANT,ACTOR,SAMPLE,sample))


@contextmanager
def running(stack, env, space, actors, source, port):
    tasks = space.views["U01"]
    space.views["U05"] = CombinedReview(space.views["U05"], ResourceDecisionView(tasks, source))
    token = secrets.token_urlsafe(32)
    env["enroll"](ACTOR,token,1,profile={"views":["U01","U05"],"operations":[],"fields":[]},role="requester")
    actors[ACTOR] = token
    endpoint = stack.enter_context(serve(env["host"],port,workspace=space))
    # The host provisions only the granted synthetic actor's named task and source digest through U01.
    # New or changed analytical inputs get their own immutable task binding.
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        registered=db.execute("SELECT task,body FROM current_sources WHERE tenant=? AND actor=? AND enabled=1 ORDER BY task",
                              (TENANT,ACTOR)).fetchall()
    for key,raw in registered:
        if not isinstance(raw, bytes):raise ValueError("A registered synthetic source must have original bytes")
        doc=json.loads(raw)
        if doc.get("tenant")!=TENANT:raise ValueError("Registered source tenant mismatch")
        scope="CAP-04/sha256:"+sha256(raw).hexdigest()
        code,_,_=http(endpoint["port"],token,"/api/views/U01",dict(operation="create_task",record_id=key,revision=0,
            parameters=dict(prompt="Compare recorded synthetic resource options, budgets with counterevidence, and leave it to people to decide.",scope=scope)))
        if code!=200:raise ValueError("Registered U01 task could not be created")
    yield dict(port=endpoint["port"],actors=actors,default=ACTOR)
