"""Knowledge governance commands for scoped native M13 sessions."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import rfc8785
from eaief.knowledge import positive,require
from eaief.knowledge.invalidation import KnowledgeConsumers


descriptor=dict(id="U08",title="Knowledge governance",columns=dict(knowledge_id="Knowledge object",content_revision="Content version",
                revision="Status version",state="Governance status",domain="Applicable domain",owner="Submitted by",consumers="Consumer status",epoch="Policy version",
                proof_ref="Available proof references"),
                actions=dict(submit="Submit candidate",verify="Independent verification",accept="Business adoption",publish="Publish knowledge",revoke="Withdraw",impact="Review withdrawal impact"),
                parameters=dict(submit={"reason":"Submission rationale"},verify={"proof_ref":"Validation evidence references (paste the available JSON array)","reason":"Verification rationale"},
                                accept={"proof_ref":"Approval evidence references (paste the available JSON array)","reason":"Adoption rationale"},
                                publish={"reason":"Reason for publication"},revoke={"reason":"Reason for withdrawal"},impact={}))


def row_id(doc):
    return sha256(rfc8785.dumps(doc.key())).hexdigest()


class KnowledgeView:
    descriptor=descriptor

    def __init__(self,resolve_session,proposal_source,consumer_paths):
        self.resolve_session=resolve_session
        self.inbox=Path(proposal_source).resolve().as_uri()+"?mode=ro"
        self.consumers=consumer_paths

    def _service(self,principal):
        require(isinstance(principal,dict) and set(principal)=={"tenant","actor","role"},"Current host identity required")
        svc=self.resolve_session(dict(principal))
        with svc._session() as (_,_,login,_):
            require(login==tuple(principal[k] for k in ("tenant","actor","role")),"Host and native knowledge identities differ")
        return svc

    @staticmethod
    def _row(doc,seq,state,owner):
        return dict(id=row_id(doc),knowledge_id=doc.knowledge_id,content_revision=doc.content_revision,revision=seq,
                    state=state,domain=doc.scope[0],owner=owner)

    def _pending(self,svc,source,db,login,now):
        if login[2]!="author":
            return []
        out=[]
        with closing(sqlite3.connect(self.inbox,uri=True)) as inbox:
            inputs=inbox.execute("SELECT tenant,knowledge_id,revision,metadata,digest FROM proposals WHERE tenant=? AND author=? AND enabled=1",login[:2])
            for tenant,key,rev,raw,pin in inputs:
                if sha256(raw).hexdigest()!=pin:continue
                doc=svc._content(json.loads(raw))
                if doc.key()!=(tenant,key,rev):continue
                try:
                    world,_=svc._world(db,source,login,now,doc)
                    if doc.key() in world.documents:continue
                    body=svc._native_bytes(source,doc.claim_ref,doc.scope)
                    svc._admit_evidence(source,world,doc,body)
                except (PermissionError,ValueError):continue
                out.append((self._row(doc,1,"pending",login[1]),doc))
        return out

    def _rows(self,svc):
        with svc._session() as (db,source,login,now):
            require(login[2] in {"author","verifier","business_approver","publisher","security","reader","custodian"},"No governance view")
            result=self._pending(svc,source,db,login,now)
            for raw, in db.execute("SELECT meta FROM documents WHERE tenant=? ORDER BY knowledge_id,revision",(login[0],)):
                doc=svc._content(json.loads(raw))
                try:
                    world,roles=svc._world(db,source,login,now,doc)
                    seq=len(world.history[doc.key()])
                    state=world.history[doc.key()][-1][0]
                    owner=world.lineage[doc.key()]["author"]
                    if login[2]=="author" and owner!=login[1]:continue
                    if login[2]=="reader":
                        svc.current_record(doc.knowledge_id,doc.content_revision,doc.scope)
                    if state=="active":
                        # A stale native claim/approval may still have a historical "active" row.
                        # Only present it as currently usable when the live release proofs agree.
                        _,body=svc._object(db,*doc.key())
                        try:
                            svc._material(source,roles,world,doc,body,"read",None)
                            world.current(doc)
                        except (ValueError,PermissionError):state="partial"
                    row=self._row(doc,seq,state,owner)
                    kind={("candidate","verifier"):"validation",("verified","business_approver"):"approval"}.get((state,login[2]))
                    if kind:
                        proofs=[]
                        for ref in source.execute("""SELECT tenant,kind,id,revision FROM attestations WHERE tenant=? AND kind=? AND live=1
                                AND json_valid(CAST(statement AS TEXT)) AND json_extract(CAST(statement AS TEXT),'$.binding')=?""",(doc.tenant,kind,doc.binding())):
                            try:
                                proof=svc._attest(source,roles,world,doc,ref,kind)
                                if proof.signer==login[1]:proofs.append(list(ref))
                            except (PermissionError,ValueError):continue
                        if len(proofs)==1:row["proof_ref"]=proofs[0]
                    result.append((row,doc))
                except (PermissionError,ValueError):continue
            return result

    def list(self,principal):
        return [row for row,_ in self._rows(self._service(principal))]

    def execute(self,principal,operation,record_id,revision,parameters):
        from eaief.ui import Stale
        svc=self._service(principal)
        require(operation in descriptor["actions"] and positive(revision) and isinstance(parameters,dict),"Invalid governance command")
        permitted={"submit":{"author"},"verify":{"verifier"},"accept":{"business_approver"},"publish":{"publisher"},
                   "revoke":{"publisher","security"},"impact":{"publisher","security","custodian"}}
        require(principal["role"] in permitted[operation],"Native role is not delegated this operation")
        matching=[(r,d) for r,d in self._rows(svc) if r["id"]==record_id]
        require(len(matching)==1,"No current permitted knowledge object")
        row,doc=matching[0]
        if row["revision"]!=revision:raise Stale("Governance status has changed. Reload to continue")
        k=doc.knowledge_id
        rev=doc.content_revision
        if operation=="impact":
            require(not parameters and row["state"]!="pending","Impact requires a known object")
            impact=KnowledgeConsumers(svc,self.consumers).impact(k,rev)
            return dict(row,consumers=impact["consumers"],epoch=impact["epoch"])
        keys={"reason","proof_ref"} if operation in {"verify","accept"} else {"reason"}
        require(set(parameters)==keys and isinstance(parameters["reason"],str) and parameters["reason"].strip(),"A reason and exact operation fields are required")
        if operation=="submit":
            require(principal["role"]=="author" and row["state"]=="pending","Submission requires a current source proposal")
            with svc._session() as (_,source,_,_),closing(sqlite3.connect(self.inbox,uri=True)) as inbox:
                inbox.execute("BEGIN")
                require(inbox.execute("SELECT 1 FROM proposals WHERE tenant=? AND knowledge_id=? AND revision=? AND author=? AND enabled=1 AND digest=?",
                        (*doc.key(),principal["actor"],doc.binding().removeprefix("sha256:"))).fetchone(),"Proposal reference has changed")
                body=svc._native_bytes(source,doc.claim_ref,doc.scope)
                # Preserve the original submission reason before attempting the immutable M13 proposal.
                with closing(sqlite3.connect(svc.state)) as journal,journal:
                    journal.execute("""CREATE TABLE IF NOT EXISTS ui_knowledge_submissions(sequence INTEGER PRIMARY KEY,
                        tenant,id,content_revision INTEGER,actor,source_sha256,reason)""")
                    journal.execute("INSERT INTO ui_knowledge_submissions(tenant,id,content_revision,actor,source_sha256,reason) VALUES(?,?,?,?,?,?)",
                                    (*doc.key(),principal["actor"],doc.binding(),parameters["reason"]))
                next_rev=svc.feedback(dict(vars(doc)),body)
            return self._row(doc,next_rev,"candidate",principal["actor"])
        state={"verify":"verified","accept":"accepted","publish":"active","revoke":"revoked"}[operation]
        try:next_rev=svc.transition(k,rev,revision,state,proof_ref=parameters.get("proof_ref"),reason=parameters["reason"])
        except (PermissionError,ValueError):
            current=next((r for r,_ in self._rows(svc) if r["id"]==record_id),None)
            if current and current["revision"]!=revision:raise Stale("Governance status has changed. Reload to continue")
            raise
        return self._row(doc,next_rev,state,row["owner"])
