"""One-process immutable content registry for FND-07. All actors and issuers are synthetic."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from pathlib import Path
from threading import RLock
import rfc8785

ROOT=Path(__file__).resolve().parents[2]
MACHINE=json.loads((ROOT/"contracts/state_machines.json").read_text(encoding="utf-8"))["knowledge"]["transitions"]
GUARDS=json.loads((ROOT/"contracts/knowledge_guards.json").read_text(encoding="utf-8"))

class Denied(ValueError):
    pass
def require(test,reason):
    if not test:raise Denied(reason)

@dataclass(frozen=True)
class Content:
    tenant:str
    knowledge_id:str
    content_revision:int
    claim_ref:tuple
    content_digest:str
    scope:tuple
    evidence_refs:tuple
    effective_from:int
    effective_until:int
    policy_epoch:int
    def key(self):
        return self.tenant,self.knowledge_id,self.content_revision
    def binding(self):
        return "sha256:"+sha256(rfc8785.dumps({k:getattr(self,k) for k in GUARDS["content_binding"]})).hexdigest()

@dataclass(frozen=True)
class Attestation:
    issuer:str
    signer:str
    binding:str
    outcome:str
    expires:int
    validation_ref:tuple=()

class Store:
    """The SIM fixture imports evidence and authenticated M09/M10 attestations out of band."""
    def __init__(self,actors,evidence,validations,approvals,read_grants):
        self.read_grants=read_grants
        self.actors,self.evidence,self.validations,self.approvals=actors,evidence,validations,approvals
        self.documents={}
        self.history={}
        self.lineage={}
        self.active={}
        self.tombstones=set()
        self.epochs={}
        self.lock=RLock()
        self.clock=10

    def actor(self,token,tenant,roles):
        user=self.actors.get(token)
        require(user and user[1]==tenant and user[2] in roles,"AUTHORITY")
        return user[0]

    def propose(self,token,content):
        with self.lock:
            tenant,_,rev=key=content.key()
            author=self.actor(token,tenant,{"author"})
            require(key not in self.documents and key not in self.tombstones and rev>0,"IMMUTABLE_CONTENT")
            require(re.fullmatch(r"sha256:[0-9a-f]{64}",content.content_digest)
                    and len(content.claim_ref)==4 and content.claim_ref[0]==tenant and content.claim_ref[1]=="information"
                    and content.evidence_refs and len(set(content.evidence_refs))==len(content.evidence_refs)
                    and content.effective_from<content.effective_until,"BAD_CONTENT")
            self.documents[key]=content
            self.lineage[key]={"author":author}
            self.history[key]=[("raw",author)]

    def attestation(self,kind,ref,c):
        is_val=kind=="validation"
        ledger=self.validations if is_val else self.approvals
        require(isinstance(ref,tuple) and len(ref)==4,"ATTESTATION_REF")
        record=ledger.get(ref)
        require(len(ref)==4 and ref[0]==c.tenant and ref[1]==kind and record
                and record.issuer==c.tenant+(":M09" if is_val else ":M10")
                and record.outcome==("pass" if is_val else "approved")
                and record.expires>self.clock and record.binding==c.binding(),"ATTESTATION")
        role="verifier" if is_val else "business_approver"
        require(any(u==(record.signer,c.tenant,role) for u in self.actors.values()),"SIGNER_REVOKED")
        return record

    def current(self,c):
        require(c.policy_epoch==self.epochs.get(c.tenant,1),"STALE_POLICY")
        require(all(r[0]==c.tenant and r[1]=="evidence" and (r,c.scope) in self.evidence
                    for r in c.evidence_refs),"EVIDENCE_SCOPE")
        require(c.effective_from<=self.clock<c.effective_until,"VALIDITY")

    def transition(self,token,key,expected_state_revision,dest,proof=None):
        with self.lock:
            require(key in self.documents,"HIDDEN")
            c=self.documents[key]; history=self.history[key]; chain=self.lineage[key]
            last=history[-1][0]
            require(dest in MACHINE[last] and len(history)==expected_state_revision,"EDGE_OR_CAS")
            require(dest!="superseded","SUCCESSOR_REQUIRED")
            roles={"candidate":{"author"},"verified":{"verifier"},"accepted":{"business_approver"},
                   "active":{"publisher"},"superseded":{"publisher"},"revoked":{"security","publisher"},
                   "quarantined":{"security","verifier"},"rejected":{"verifier","business_approver"}}
            actor=self.actor(token,c.tenant,roles[dest])
            pointer=(c.tenant,c.knowledge_id,c.scope)
            if dest=="candidate":
                require(actor==chain["author"],"AUTHOR")
            if dest in ("verified","accepted","active"):
                self.current(c)
                val_ref=proof if dest=="verified" else chain["validation_ref"]
                val=self.attestation("validation",val_ref,c)
                require(val.signer!=chain["author"],"INDEPENDENCE")
                if dest=="verified":
                    require(actor==val.signer,"VERIFIER")
                    chain["validation_ref"]=val_ref
                else:
                    app_ref=proof if dest=="accepted" else chain["approval_ref"]
                    approval=self.attestation("approval",app_ref,c)
                    require(approval.validation_ref==val_ref and len({approval.signer,val.signer,chain["author"]})==3,"APPROVAL_SCOPE_OR_INDEPENDENCE")
                    if dest=="accepted":
                        require(actor==approval.signer,"APPROVER")
                        chain["approval_ref"]=app_ref
                    else:
                        require(actor not in {approval.signer,val.signer,chain["author"]},"PUBLISHER_INDEPENDENCE")
                        old=self.active.get(pointer)
                        if old:
                            require(self.documents[old].content_revision<c.content_revision,"OLDER_PUBLICATION")
                            self.history[old].append(("superseded",actor))
                        self.active[pointer]=key
            if dest in ("revoked","quarantined","superseded"):
                if self.active.get(pointer)==key:self.active.pop(pointer)
            if dest=="revoked":
                self.tombstones.add(key)
                self.epochs[c.tenant]=1+self.epochs.get(c.tenant,1)
            history.append((dest,actor))
            return len(history)

    def read(self,token,key,scope):
        with self.lock:
            c=self.documents.get(key)
            require(c,"HIDDEN")
            actor=self.actor(token,c.tenant,{"reader"})
            require((c.tenant,actor,scope) in self.read_grants,"READ_SCOPE")
            require(scope==c.scope and key not in self.tombstones and
                    self.active.get((c.tenant,c.knowledge_id,scope))==key,"INACTIVE")
            self.current(c)
            chain=self.lineage[key]
            self.attestation("validation",chain["validation_ref"],c)
            self.attestation("approval",chain["approval_ref"],c)
            return c.content_digest

