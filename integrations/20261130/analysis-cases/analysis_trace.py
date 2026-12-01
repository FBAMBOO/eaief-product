"""Seal the matched-analysis trace against its actual source, independent validation and tool receipts."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import secrets
import sqlite3

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
import rfc8785
from eaief.audit.claims import SQLiteTraceStore,ClaimTraceReader
from eaief.audit.trace_policy import provision_analytical_authority,register_analytical_policy


def digest(value):return sha256(rfc8785.dumps(value)).hexdigest()


class MatchedAnalysisPublication:
    def __init__(self,folder,tenant,task):
        self.path=folder/"analysis-trace.sqlite"
        self.tenant=tenant
        self.task=task
        self.signer=Ed25519PrivateKey.generate()
        self.reader_token=os.environ.get("EAIEF_TRACE_READ_TOKEN") or secrets.token_urlsafe(32)
        schema=Path(__file__).resolve().parents[3]/"src/eaief/audit/claim_archive.sql"
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(schema.read_text("utf8"))
        provision_analytical_authority(self.path,tenant,task,self.signer.public_key().public_bytes_raw())

    def complete(self,profile,gate,initial,revised,plan,query,proof):
        """Only the analytical path calls this after its independent keyed validation succeeds."""
        artifact=proof["original_artifact"];source=proof["source_observation"]
        validation=proof["validation"]["validation"]
        subject=artifact["subject_ref"];identity=subject["id"];tenant=self.tenant
        if (plan["plan"]["task_id"]!=self.task or subject["tenant"]!=tenant or validation["task_id"]!=self.task
                or validation["subject_ref"]!=subject or source["subject_ref"]!=subject
                or validation["status"]!="pass" or proof["validation"]["differences"]
                or gate["decision"]!="Ready" or gate["binding"]["tenant"]!=tenant or gate["binding"]["task"]!=self.task
                or not (profile["watermark"]==query["watermark"]==artifact["watermark"]==source["watermark"])
                or not (plan["digest"]==query["plan_digest"]==artifact["plan_digest"]==source["plan_digest"])
                or not (query["rows"]==artifact["rows"]==source["rows"])):
            raise ValueError("Analytical source, plan, output or independent validation mismatch")
        signatures=proof["signed"]
        if signatures["artifact"]["key"]==signatures["readback"]["key"]:
            raise ValueError("Distinct artifact and readback authorities required")
        for name,expected in (("artifact",artifact),("readback",source)):
            token=signatures[name]
            if token["document"]!=expected:raise ValueError("Validation envelope differs from its native subject")
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(token["key"])).verify(bytes.fromhex(token["signature"]),rfc8785.dumps(expected))
        values=[]
        def add(kind,key,rev,issuer,document):
            values.append((dict(tenant=tenant,kind=kind,id=key,revision=rev,producer=issuer,sha256=digest(document)),document))
        add("source","matched-source",subject["revision"],source["issuer"],source)
        add("artifact",identity,subject["revision"],artifact["issuer"],artifact)
        add("validation",validation["id"],validation["revision"],validation["producer_ref"],validation)
        add("policy",gate["receipt_id"],gate["source_revision"],"G2/"+self.task,gate)
        add("plan",plan["reference"]["id"],plan["reference"]["revision"],"Planner/"+self.task,plan)
        add("tool",query["sql_sha256"],subject["revision"],"query/"+self.task,query)
        tools={r["id"]:r for r in initial["tools"]}
        for name,required in plan["capabilities"].items():
            descriptor=tools[name]
            if digest(descriptor)!=required["digest"]:raise ValueError("Unbound versioned tool contract")
            add("contract",name,descriptor["revision"],descriptor["producer_ref"],descriptor)
        for generation in (initial,revised):
            ctx=generation["context"];r=generation["reference"];received=generation["receiver"]
            if (ctx["task_id"]!=self.task or r["tenant"]!=tenant or received["task"]!=self.task
                    or not (digest(received["body"])==received["sha256"]==generation["receipt"]["body_sha256"])):
                raise ValueError("Unbound context or receiver")
            add("context",r["id"],r["revision"],ctx["producer_ref"],ctx)
            add("evidence","scoped-facts",r["revision"],ctx["producer_ref"],generation["evidence"])
        refs=[r for r,_ in values]
        claim=dict(tenant=tenant,task=self.task,id=identity,evidence=refs)
        policy=dict(tenant=tenant,task=self.task,id=identity,profile="analytical/v1",origins=refs)
        register_analytical_policy(self.path,policy,self.signer.sign(rfc8785.dumps(policy)))
        access=sha256(self.reader_token.encode()).hexdigest()
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("INSERT INTO claim VALUES(?,?,?,?)",(tenant,self.task,identity,rfc8785.dumps(claim)))
            db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,unixepoch()+3600)",(tenant,self.task,identity,access))
            for r,doc in values:
                key=(tenant,r["kind"],r["id"],r["revision"])
                db.execute("INSERT INTO origin VALUES(?,?,?,?,?,?)",(*key,r["producer"],rfc8785.dumps(doc)))
                db.execute("INSERT INTO origin_grant VALUES(?,?,?,?,?,unixepoch()+3600)",(*key,access))
        result=ClaimTraceReader(SQLiteTraceStore(self.path,self.reader_token)).read(self.task,identity)
        if result["state"]!="verified" or result["origins"]!=refs:raise ValueError("Incomplete analytical claim")
        return result
