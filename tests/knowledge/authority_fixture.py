"""Provision independent identities, original claims, eligible evidence and attestations for local M13 trials."""
from contextlib import closing
from hashlib import sha256
import secrets
import sqlite3
import sys
from pathlib import Path

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
SCOPE=("local-domain","SIM","research")


def sha(raw):
    return sha256(raw).hexdigest()


class NativeKnowledge:
    def __init__(self,out,tenants=("tenant-A","tenant-B")):
        self.out=out
        self.auth=out/"native-authority.sqlite"
        self.state=out/"knowledge.sqlite"
        self.tokens={}
        self.keys={}
        with closing(sqlite3.connect(self.auth)) as db,db:
            db.executescript((ROOT/"src/eaief/knowledge/authority.sql").read_text("utf8"))
            for tenant in tenants:
                for role in ("author","verifier","business_approver","publisher","security","reader","custodian"):
                    token=secrets.token_urlsafe(24)
                    self.tokens[tenant,role]=token
                    self.keys[tenant,role]=key=Ed25519PrivateKey.generate()
                    db.execute("INSERT INTO principals VALUES(?,?,?,?,?,?,?)",(
                        sha(token.encode()),tenant,role,role,30,1,key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
                    db.execute("INSERT INTO native_scope VALUES(?,?,?,?,1)",(tenant,role,role,rfc8785.dumps(SCOPE)))
                token=secrets.token_urlsafe(24)
                self.tokens[tenant,"dual"]=token
                db.execute("INSERT INTO principals VALUES(?,?,?,?,?,?,?)",(
                    sha(token.encode()),tenant,"business_approver","publisher",30,1,
                    self.keys[tenant,"business_approver"].public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
                db.execute("INSERT INTO native_scope VALUES(?,?,?,?,1)",(tenant,"business_approver","publisher",rfc8785.dumps(SCOPE)))
                token=secrets.token_urlsafe(24)
                self.tokens[tenant,"relay"]=token
                relay=tenant+":M12"
                pub=Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
                db.execute("INSERT INTO principals VALUES(?,?,?,?,?,?,?)",(sha(token.encode()),tenant,relay,"event_relay",30,1,pub))
                db.execute("INSERT INTO native_scope VALUES(?,?,?,?,1)",(tenant,relay,"event_relay",rfc8785.dumps(SCOPE)))

    def content(self,tenant,key,rev,*,text=None,epoch=1,expires=26):
        content=(text or f"source-verified {tenant}/{key}/{rev}").encode()
        claim_id=key+"/native-claim"
        evidence_id=key+"/original"
        ev=rfc8785.dumps(dict(source=tenant,version=rev,original=sha(content)))
        claim=[tenant,"information",claim_id,rev]
        evidence=[tenant,"evidence",evidence_id,rev]
        ref=dict(tenant=tenant,knowledge_id=key,content_revision=rev,claim_ref=claim,content_digest="sha256:"+sha(content),
                 scope=list(SCOPE),evidence_refs=[evidence],effective_from=1,effective_until=expires,policy_epoch=epoch)
        binding="sha256:"+sha(rfc8785.dumps(ref))
        with closing(sqlite3.connect(self.auth)) as db,db:
            for r,raw in ((claim,content),(evidence,ev)):
                db.execute("INSERT INTO source_objects VALUES(?,?,?,?,?,?,?,1)",(*r,rfc8785.dumps(SCOPE),sha(raw),raw))
            val=[tenant,"validation",key+"/validator",rev]
            app=[tenant,"approval",key+"/approver",rev]
            for kind,actor,issuer,result,r,previous in (("validation","verifier","M09","pass",val,None),
                     ("approval","business_approver","M10","approved",app,val)):
                statement=dict(ref=r,issuer=tenant+":"+issuer,signer=actor,binding=binding,outcome=result,expires=24,
                               validation_ref=previous)
                raw=rfc8785.dumps(statement)
                sig=self.keys[tenant,actor].sign(raw)
                db.execute("INSERT INTO attestations VALUES(?,?,?,?,?,?,1)",(*r,raw,sig))
        return ref,content,val,app

    def service(self,inputs,role,tenant="tenant-A",clock=lambda:10,validation_reopen=None):
        from eaief.knowledge import KnowledgeService
        return KnowledgeService(inputs,self.auth,self.state,self.tokens[tenant,role],clock=clock,validation_reopen=validation_reopen)
