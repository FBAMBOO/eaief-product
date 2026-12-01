"""Durable M13 release decisions over scoped original bytes and current independent attestations."""
from contextlib import closing,contextmanager
from datetime import datetime,timezone
from functools import lru_cache
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import time

import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def require(condition,reason):
    if not condition:
        raise PermissionError(reason)


def positive(n):
    return type(n) is int and 0<n<=2**53-1


def reference(value,tenant,kind):
    require(isinstance(value,(list,tuple)) and len(value)==4 and value[0]==tenant and value[1]==kind and
            isinstance(value[2],str) and value[2].strip() and positive(value[3]),"Invalid versioned reference")
    return tuple(value)


def typed_ref(tenant,kind,key,revision):
    return dict(tenant=tenant,kind=kind,id=key,revision=revision)


def timestamp(value):
    return datetime.fromtimestamp(value,timezone.utc).isoformat()


@lru_cache(maxsize=4)
def guard_module(inputs):
    hashes={"f1/knowledge/guard.py":"aae398b63e60c94af0f14839d2673dd5e867aefaed2792f3dc76cac6e85fd5a1",
            "contracts/knowledge_guards.json":"f17f08b6159ec3cf431d156d50ecea03261aec9448b2f11fed4fbeee1048551e",
            "contracts/state_machines.json":"3a8eea62d5801bc26b78cb3416b5d4edd42e9a15f2fbb484f4849d190baa6387"}
    root=inputs/"F11"
    for name,digest in hashes.items():
        require(sha256((root/name).read_bytes()).hexdigest()==digest,"Unverified knowledge contract")
    spec=importlib.util.spec_from_file_location("_eaief_knowledge_guard_f11",root/"f1/knowledge/guard.py")
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module


class KnowledgeService:
    def __init__(self,verified,authority_path,state_path,token,*,clock=time.time,validation_reopen=None):
        self.guard=guard_module(Path(verified).resolve())
        self.authority=Path(authority_path).resolve()
        self.state=Path(state_path).resolve()
        require(self.state!=self.authority,"State and independent authority must be distinct")
        self.token=sha256(token.encode()).hexdigest()
        self.clock=clock
        self.validation_reopen=validation_reopen
        with closing(sqlite3.connect(self.state)) as db:
            db.executescript("""
             CREATE TABLE IF NOT EXISTS documents(tenant,knowledge_id,revision INTEGER,meta BLOB,body BLOB,
                 PRIMARY KEY(tenant,knowledge_id,revision));
             CREATE TABLE IF NOT EXISTS history(tenant,knowledge_id,revision INTEGER,state_revision INTEGER,state,actor,reason,
                 proof BLOB,occurred_at INTEGER,PRIMARY KEY(tenant,knowledge_id,revision,state_revision));
             CREATE TABLE IF NOT EXISTS epochs(tenant PRIMARY KEY,revision INTEGER NOT NULL);
             CREATE TABLE IF NOT EXISTS relayed_events(tenant,id,revision INTEGER,relay,body BLOB,
                 PRIMARY KEY(tenant,id,revision));
             """)

    @contextmanager
    def _session(self,*,write=False):
        with closing(sqlite3.connect(self.state,timeout=8)) as db,closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True,timeout=8)) as source:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            source.execute("BEGIN")
            # Rollback-mode shared read locks pin independently administered rights through the local commit.
            require(source.execute("PRAGMA journal_mode").fetchone()[0] in {"delete","persist","truncate"},"Authority must support pinned reads")
            now=int(self.clock())
            login=source.execute("SELECT tenant,principal,role FROM principals WHERE token_hash=? AND enabled=1 AND expires>?",
                                 (self.token,now)).fetchone()
            require(login,"Current source identity required")
            yield db,source,login,now
            if write:
                require(int(self.clock())==now or source.execute("SELECT 1 FROM principals WHERE token_hash=? AND enabled=1 AND expires>?",
                                (self.token,int(self.clock()))).fetchone(),"Principal expired before commit")
                db.commit()

    def _content(self,d):
        require(isinstance(d,dict) and set(d)==set(self.guard.GUARDS["content_binding"]),"Invalid content binding")
        tenant=d["tenant"]
        require(all(isinstance(d[k],str) and d[k].strip() for k in ("tenant","knowledge_id","content_digest")) and
                positive(d["content_revision"]) and positive(d["policy_epoch"]) and
                type(d["effective_from"]) is int and type(d["effective_until"]) is int and
                isinstance(d["scope"],(list,tuple)) and len(d["scope"])==3 and all(isinstance(x,str) and x.strip() for x in d["scope"])
                and isinstance(d["evidence_refs"],(list,tuple)),"Ill-typed knowledge scope, time or revision")
        return self.guard.Content(**(d|dict(claim_ref=reference(d["claim_ref"],tenant,"information"),
             evidence_refs=tuple(reference(r,tenant,"evidence") for r in d["evidence_refs"]),scope=tuple(d["scope"]))))

    def _world(self,db,source,login,now,doc):
        tenant=login[0]
        require(tenant==doc.tenant,"Foreign tenant")
        scope=rfc8785.dumps(doc.scope)
        rows=source.execute("""SELECT p.token_hash,p.principal,p.role,p.public_key FROM principals p
           JOIN native_scope g USING(tenant,principal,role) WHERE p.tenant=? AND g.scope=? AND g.enabled=1
           AND p.enabled=1 AND p.expires>?""",(tenant,scope,now)).fetchall()
        principals={token:(name,tenant,role) for token,name,role,_ in rows}
        require(self.token in principals,"No current resource grant")
        world=self.guard.Store(principals,set(),{},{},{(tenant,name,doc.scope) for _,name,role,_ in rows if role=="reader"})
        world.clock=now
        epoch=db.execute("SELECT revision FROM epochs WHERE tenant=?",(tenant,)).fetchone()
        world.epochs[tenant]=epoch[0] if epoch else 1
        for rev,meta in db.execute("SELECT revision,meta FROM documents WHERE tenant=? AND knowledge_id=?",(tenant,doc.knowledge_id)):
            key=(tenant,doc.knowledge_id,rev)
            c=self._content(json.loads(meta))
            require(c.key()==key,"Stored content identity changed")
            world.documents[key]=c
            hist=list(db.execute("SELECT state_revision,state,actor,proof FROM history WHERE tenant=? AND knowledge_id=? AND revision=? ORDER BY state_revision",key))
            require(hist and [x[0] for x in hist]==list(range(1,len(hist)+1)) and hist[0][1]=="raw","Incomplete release history")
            world.history[key]=[(state,actor) for _,state,actor,_ in hist]
            world.lineage[key]={"author":hist[0][2]}
            for _,state,_,raw in hist:
                if state in {"verified","accepted"}:
                    kind="validation" if state=="verified" else "approval"
                    world.lineage[key][kind+"_ref"]=reference(json.loads(raw),tenant,kind)
            if hist[-1][1]=="active":
                pointer=tenant,doc.knowledge_id,c.scope
                require(pointer not in world.active,"Ambiguous published pointer")
                world.active[pointer]=key
            if hist[-1][1]=="revoked":
                world.tombstones.add(key)
        return world,rows

    @staticmethod
    def _native_bytes(source,ref,scope):
        row=source.execute("SELECT sha256,original FROM source_objects WHERE tenant=? AND kind=? AND id=? AND revision=? AND scope=? AND live=1",
                           (*ref,rfc8785.dumps(scope))).fetchone()
        require(row and isinstance(row[1],bytes) and row[0]==sha256(row[1]).hexdigest(),"Native source unavailable or changed")
        return row[1]

    def _admit_evidence(self,source,world,doc,payload):
        require(self._native_bytes(source,doc.claim_ref,doc.scope)==payload and
                doc.content_digest=="sha256:"+sha256(payload).hexdigest(),"Claim no longer matches original bytes")
        for ref in doc.evidence_refs:
            self._native_bytes(source,ref,doc.scope)
            world.evidence.add((ref,doc.scope))

    def _attest(self,source,rows,world,doc,ref,kind):
        ref=reference(ref,doc.tenant,kind)
        entry=source.execute("SELECT statement,signature FROM attestations WHERE tenant=? AND kind=? AND id=? AND revision=? AND live=1",ref).fetchone()
        require(entry,"Missing native attestation")
        raw,signature=entry
        a=json.loads(raw)
        require(rfc8785.dumps(a)==raw and reference(a["ref"],doc.tenant,kind)==ref and positive(a["expires"]),
                "Unbound statement")
        role="verifier" if kind=="validation" else "business_approver"
        signing_keys={key for _,name,r,key in rows if name==a["signer"] and r==role}
        require(len(signing_keys)==1,"Unknown or ambiguous signer")
        signer_key=next(iter(signing_keys))
        require(all(name==a["signer"] for _,name,_,key in rows if key==signer_key),"Signer key assigned to multiple principals")
        try:Ed25519PublicKey.from_public_bytes(signer_key).verify(signature,raw)
        except (InvalidSignature,ValueError) as e:raise PermissionError("Invalid attestation signature") from e
        external=a.get("native_validation_ref")
        if external is not None:
            require(kind=="validation" and self.validation_reopen is not None,"Independent validator unavailable")
            current=self.validation_reopen(external)
            proof=current["validation"]
            require(current["reference"]==external and external.get("tenant")==doc.tenant and proof["status"]=="pass" and
                    proof["subject_ref"]==dict(tenant=doc.tenant,kind="artifact",id=doc.binding(),revision=doc.content_revision) and
                    proof["producer_ref"]==doc.tenant+":M09" and proof["evidence_refs"],"Independent validation subject changed")
        previous=reference(a["validation_ref"],doc.tenant,"validation") if kind=="approval" else ()
        record=self.guard.Attestation(a["issuer"],a["signer"],a["binding"],a["outcome"],a["expires"],previous)
        (world.approvals if kind=="approval" else world.validations)[ref]=record
        return world.attestation(kind,ref,doc)

    def _material(self,source,rows,world,doc,body,dest,proof):
        self._admit_evidence(source,world,doc,body)
        chain=world.lineage[doc.key()]
        val_ref=proof if dest=="verified" else chain.get("validation_ref")
        val=self._attest(source,rows,world,doc,val_ref,"validation")
        require(val.signer!=chain["author"],"Verifier must differ from author")
        if dest!="verified":
            app_ref=proof if dest=="accepted" else chain.get("approval_ref")
            app=self._attest(source,rows,world,doc,app_ref,"approval")
            require(app.validation_ref==val_ref and len({chain["author"],val.signer,app.signer})==3,"Approval or role binding changed")

    @staticmethod
    def _object(db,tenant,key,rev):
        require(isinstance(key,str) and key.strip() and positive(rev),"Invalid persistent reference")
        row=db.execute("SELECT meta,body FROM documents WHERE tenant=? AND knowledge_id=? AND revision=?",(tenant,key,rev)).fetchone()
        require(row,"Knowledge unavailable")
        return json.loads(row[0]),row[1]

    def feedback(self,metadata,body):
        doc=self._content(metadata)
        require(isinstance(body,bytes),"Original bytes required")
        with self._session(write=True) as (db,source,login,now):
            world,_=self._world(db,source,login,now,doc)
            self._admit_evidence(source,world,doc,body)
            world.propose(self.token,doc)
            world.transition(self.token,doc.key(),1,"candidate")
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?)",(*doc.key(),rfc8785.dumps(metadata),body))
            db.executemany("INSERT INTO history VALUES(?,?,?,?,?,?,?,?,?)",
                           [(*doc.key(),i,state,actor,"feedback",None,now) for i,(state,actor) in enumerate(world.history[doc.key()],1)])
        return 2

    def transition(self,key,revision,expected_state_revision,dest,*,proof_ref=None,reason=""):
        require(positive(expected_state_revision) and isinstance(dest,str) and
                (dest not in {"quarantined","rejected","revoked"} or isinstance(reason,str) and reason.strip()),"Invalid transition request")
        with self._session(write=True) as (db,source,login,now):
            meta,body=self._object(db,login[0],key,revision)
            doc=self._content(meta)
            world,rows=self._world(db,source,login,now,doc)
            proof=None
            if dest in ("verified","accepted"):
                proof=reference(proof_ref,doc.tenant,"validation" if dest=="verified" else "approval")
            else:
                require(proof_ref is None,"Unexpected proof")
            require(len(world.history[doc.key()])==expected_state_revision and dest in self.guard.MACHINE[world.history[doc.key()][-1][0]],"Stale transition or invalid edge")
            if dest in ("verified","accepted","active"):
                self._material(source,rows,world,doc,body,dest,proof)
                effective=int(self.clock())
                if effective!=now:
                    world,rows=self._world(db,source,login,effective,doc)
                    self._material(source,rows,world,doc,body,dest,proof)
            lengths={k:len(h) for k,h in world.history.items()}
            result=world.transition(self.token,doc.key(),expected_state_revision,dest,proof)
            for k,history in world.history.items():
                for i,(state,actor) in enumerate(history[lengths[k]:],lengths[k]+1):
                    db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,?,?,?)",(*k,i,state,actor,reason,rfc8785.dumps(proof) if proof else None,now))
            if dest=="revoked":
                db.execute("INSERT INTO epochs VALUES(?,?) ON CONFLICT(tenant) DO UPDATE SET revision=excluded.revision",
                           (doc.tenant,world.epochs[doc.tenant]))
            return result

    def _read(self,key,revision,scope,*,record):
        with self._session() as (db,source,login,now):
            meta,body=self._object(db,login[0],key,revision)
            doc=self._content(meta)
            require(doc.scope==tuple(scope),"Different scope")
            world,rows=self._world(db,source,login,now,doc)
            require(world.active.get((doc.tenant,key,doc.scope))==doc.key(),"Inactive knowledge")
            self._material(source,rows,world,doc,body,"read",None)
            effective=int(self.clock())
            if effective!=now:
                world,rows=self._world(db,source,login,effective,doc)
                self._material(source,rows,world,doc,body,"read",None)
            world.read(self.token,doc.key(),doc.scope)
            if not record:return body
            hist=world.history[doc.key()]
            chain=world.lineage[doc.key()]
            seq=len(hist)
            t=doc.tenant
            entered,changed=db.execute("SELECT min(occurred_at),max(occurred_at) FROM history WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key()).fetchone()
            domain,environment,purpose=doc.scope
            return dict(id=key,tenant=t,revision=seq,content_revision=revision,state=hist[-1][0],owner=chain["author"],producer_ref=t+":M13",
                content_digest=doc.content_digest,claim_ref=typed_ref(*doc.claim_ref),evidence_refs=[typed_ref(*r) for r in doc.evidence_refs],
                validation_refs=[typed_ref(*chain["validation_ref"])],approval_refs=[typed_ref(*chain["approval_ref"])],
                transition_ref=self._event_ref(doc,seq),scope=dict(domains=[domain],environment=environment,purpose=purpose,
                    resource_ids=[doc.claim_ref[2]],data_classes=[],constraints=[]),
                temporal=dict(valid_from=dict(kind="instant",value=timestamp(doc.effective_from)),valid_until=dict(kind="instant",value=timestamp(doc.effective_until)),
                    recorded_from=timestamp(entered),recorded_until=None,observed_at=timestamp(changed),ingested_at=timestamp(entered),
                    event_at=timestamp(changed),watermark=str(seq)))

    def read(self,key,revision,scope):
        return self._read(key,revision,scope,record=False)

    def current_record(self,key,revision,scope):
        return self._read(key,revision,scope,record=True)

    @staticmethod
    def _event_ref(doc,seq):
        return typed_ref(doc.tenant,"event",sha256(rfc8785.dumps([*doc.key(),seq])).hexdigest(),seq)

    def _envelope(self,db,source,login,now,key,revision,event_ref,relay):
        meta,_=self._object(db,login[0],key,revision)
        doc=self._content(meta)
        self._world(db,source,login,now,doc)
        seq=event_ref.get("revision") if isinstance(event_ref,dict) else None
        require(positive(seq) and seq>=2 and event_ref==self._event_ref(doc,seq),"Unbound transition reference")
        rows=db.execute("SELECT state,occurred_at FROM history WHERE tenant=? AND knowledge_id=? AND revision=? AND state_revision IN (?,?) ORDER BY state_revision",
                        (*doc.key(),seq-1,seq)).fetchall()
        require(len(rows)==2,"Unknown transition")
        ident=event_ref["id"]
        return dict(id=ident,source=login[0]+":M13",type="knowledge.transition",specversion="1.0",time=timestamp(rows[1][1]),
                    subject=key,tenant=doc.tenant,task_id=None,sequence=seq,producer_ref=relay,
                    trace_id=ident,schema_version="2.0",causation_id=self._event_ref(doc,seq-1)["id"],origin_producer_ref=doc.tenant+":M13",
                    data=dict(knowledge_ref=typed_ref(doc.tenant,"knowledge",key,revision),old_state=rows[0][0],new_state=rows[1][0]))

    def relay_transition(self,key,revision,event_ref):
        with self._session(write=True) as (db,source,login,now):
            tenant,principal,role=login
            require(role=="event_relay" and principal in (tenant+":M12",tenant+":M15"),"Current trusted M12/M15 relay required")
            event=self._envelope(db,source,login,now,key,revision,event_ref,principal)
            locator=(tenant,event["id"],event["sequence"])
            raw=rfc8785.dumps(event)
            db.execute("INSERT INTO relayed_events VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",(*locator,principal,raw))
            require(db.execute("SELECT relay,body FROM relayed_events WHERE tenant=? AND id=? AND revision=?",locator).fetchone()==(principal,raw),
                    "Different stored relay receipt")
            return event

    def history_event(self,key,revision,event_ref):
        with self._session() as (db,source,login,now):
            require(login[2] in ("security","custodian") and isinstance(event_ref,dict),"Historical reader role required")
            row=db.execute("SELECT relay,body FROM relayed_events WHERE tenant=? AND id=? AND revision=?",
                           (login[0],event_ref.get("id"),event_ref.get("revision"))).fetchone()
            require(row and row[0] in (login[0]+":M12",login[0]+":M15"),"No authorized relay receipt")
            current=self._envelope(db,source,login,now,key,revision,event_ref,row[0])
            require(rfc8785.dumps(current)==row[1],"Changed transition or relay receipt")
            return current
