"""Provision independent approval keys and registered workflow steps for isolated decision views."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from eaief.approval import ApprovalService,ROLES,provision,digest
from eaief.budget import BudgetLedger
from eaief.reconciliation import Reconciler
from eaief.ui.view_6 import ApprovalInbox
from eaief.ui.view_7 import RecoveryView


class DecisionsFixture:
    def __init__(self,out,execution):
        self.out=Path(out);self.f=execution;self.tenant="site_east"
        self.source=self.out/"native-approval.sqlite";self.command_file=self.out/"operator-commands.sqlite"
        self.keys={a:Ed25519PrivateKey.generate() for a in ("author-a","approver-a","other-approver","executor-a")}
        self.approval=ApprovalInbox(self.source,lambda t,a:self.keys[a].public_key().public_bytes_raw() if t==self.tenant and a in self.keys else None,
                                    lambda t,a,body:self.keys[a].sign(body))
        self.br=execution["client"]()
        self.recovery=Reconciler(self.br)
        self.steps=BudgetLedger(self.out/"workflow.sqlite",self.out/"workflow-native.sqlite")
        self.steps.initialize({"count":40})
        self.bindings={}
        def workflow(tenant,actor,key):
            if (tenant,actor,key) not in self.bindings:raise PermissionError("Unregistered workflow binding")
            return self.steps,self.bindings[tenant,actor,key]
        self.view7=RecoveryView(lambda tenant,actor:execution["client"](tenant,actor),self.command_file,workflow)

    def approval_request(self,key,approver="approver-a",*,quantity=2):
        public={role:self.keys[name].public_key().public_bytes_raw() for role,name in zip(ROLES,("author-a",approver,"executor-a"))}
        target="resource-"+key
        provision(self.source,self.tenant,target,1,1,public)
        q=dict(operation=key,tenant=self.tenant,subject="requester",target=target,environment="isolated-sim",revision=1,
               epoch=1,purpose="bounded-test",effect="append-marker",params={"quantity":quantity})
        now=int(time.time())
        g={"request":digest(q),"from":now-30,"expires":now+600,"signer":"approver","subject":"requester","delegate":"executor","max_quantity":quantity}
        self.approval.enqueue(q,g,self.keys["author-a"].sign(rfc8785.dumps(q)),"author-a",approver)
        return q,g

    def execute_approved(self,key):
        with closing(sqlite3.connect(self.source.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            qr,gr,sr,sg=db.execute("SELECT request,grant,request_signature,approval_signature FROM approval_inbox WHERE tenant=? AND id=?",(self.tenant,key)).fetchone()
        q,g=json.loads(qr),json.loads(gr)
        ds=self.keys["executor-a"].sign(rfc8785.dumps({"request":digest(q),"approval":digest(g)}))
        return ApprovalService(self.source).submit(q,g,request_signature=sr,approval_signature=sg,dispatch_signature=ds)

    def operation(self,key,state):
        f=self.f;f["register"](key);q=f["request"](key);self.recovery.prepare(q)
        self.steps.add(key,"Authenticated local workflow step for "+key,{"count":1},actor="operator")
        self.bindings[self.tenant,"operator",key]=key
        if state!="prepared":
            ref=f["validated"](q);pr=f["approve"](q,ref)
            if state=="unknown_effect":
                original=self.br.source.submit
                def lost(*args):raise OSError("fixture relay discarded request")
                self.br.source.submit=lost
                try:self.recovery.dispatch(self.tenant,key,ref,pr)
                finally:self.br.source.submit=original
            elif state=="verified":
                assert self.recovery.dispatch(self.tenant,key,ref,pr)=="verified"
        return q

