"""Isolated named roles, current source proposals and real knowledge/custody services for U08."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/knowledge")]
from authority_fixture import NativeKnowledge
from eaief.knowledge.invalidation import initialize_projection


class KnowledgeFixture:
    def __init__(self,inputs,out):
        from eaief.ui.view_8 import KnowledgeView
        out.mkdir(parents=True,exist_ok=False)
        self.inputs=inputs
        self.native=NativeKnowledge(out,tenants=("site_east","site_west"))
        self.targets={"index":out/"index.sqlite","cache":out/"cache.sqlite"}
        for name,path in self.targets.items():initialize_projection(name,path)
        self.inbox=out/"inbox.sqlite"
        with closing(sqlite3.connect(self.inbox)) as db,db:
            db.executescript((ROOT/"src/eaief/ui/view_8/inbox.sql").read_text(encoding="utf8"))
        self.host_tokens={}
        def resolve(identity):
            t,n,role=(identity[k] for k in ("tenant","actor","role"))
            if n!=role or (t,role) not in self.native.tokens:
                raise PermissionError("No independently provisioned M13 session")
            return self.native.service(inputs,role,t)
        self.view=KnowledgeView(resolve,self.inbox,self.targets)
        self.material={}

    def proposal(self,key,tenant="site_east",rev=1,*,epoch=1):
        record=self.native.content(tenant,key,rev,epoch=epoch)
        self.material[tenant,key,rev]=record
        meta=record[0]
        with closing(sqlite3.connect(self.inbox)) as db,db:
            db.execute("INSERT INTO proposals VALUES(?,?,?,?,?,?,1)",(tenant,key,rev,"author",rfc8785.dumps(meta),sha256(rfc8785.dumps(meta)).hexdigest()))
        return record

    def enroll(self,host):
        for role in ("author","verifier","business_approver","publisher","security","reader","custodian"):
            token=secrets.token_urlsafe(32)
            self.host_tokens[role]=token
            host["enroll"](role,token,1,profile=dict(views=["U08"],operations=[],fields=[]),role=role)

    def observe(self,key,tenant="site_east",revision=1):
        with closing(sqlite3.connect(self.native.state.resolve().as_uri()+"?mode=ro",uri=True)) as original:
            return [list(r) for r in original.execute("SELECT state_revision,state,actor,reason FROM history WHERE tenant=? AND knowledge_id=? AND revision=? ORDER BY state_revision",
                                                      (tenant,key,revision))]


def register_knowledge(stack,inputs,pg,directory):
    fixture=KnowledgeFixture(inputs,Path(directory)/"knowledge-governance")
    fixture.proposal("Knowledge candidate for approval")
    identities={role:role for role in ("author","verifier","business_approver","publisher","security","reader","custodian")}
    return fixture.view,identities,fixture.observe
