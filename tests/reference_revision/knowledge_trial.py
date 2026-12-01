"""Run each role of one local synthetic knowledge lifecycle in its assigned session."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_hex
import sqlite3
import sys
from time import time
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785
import win32crypt

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"ops"),str(ROOT/"src")]
from assess_reference_admission import OUT, REV, OWNER, read, ref, write, content
from eaief.knowledge import KnowledgeService
from eaief.knowledge.invalidation import KnowledgeConsumers, initialize_projection

BASE=OUT/"knowledge-004"
AUTH=BASE/"authority.sqlite"
STATE=BASE/"knowledge.sqlite"
CANDIDATE=REV/"reference-product-004/EAIEF-REF.zip"
KEYS=Path(os.environ["LOCALAPPDATA"])/"EAIEF/ReferenceTrialCustody/knowledge-cr004-001"
TENANT="reference-knowledge"
ITEM="north-202802-local-rate"
SCOPE=("local-domain","SIM","research")
ROLES={"author":"Codex /root/formalchange","verifier":"Codex /root/reftrial","business_approver":"Codex /root/fullf4",
       "publisher":"Codex /root","custodian":"Codex /root/formalchange","reader":"Codex /root/formalchange"}
STATEMENT="For the February 2028 reference fixture, North produced 12 units in 3 production hours (4 units per production hour)."
OPERATOR=ROLES | {"security":ROLES["custodian"]}


def canonical(obj):
    return rfc8785.dumps(obj)


def now():
    return datetime.now(timezone.utc).isoformat()


def setup():
    BASE.mkdir(exist_ok=False)
    KEYS.mkdir(exist_ok=False,parents=True)
    with ZipFile(CANDIDATE) as z:
        inventory=json.loads(z.read("inventory.json"))
        for file in ("src/eaief/knowledge/__init__.py","src/eaief/knowledge/authority.sql"):
            assert ref(ROOT/file)["sha256"]==inventory[file]==sha256(z.read(file)).hexdigest()
    verified=ref(REV/"f3-independent-seal-001/gold.json")
    source=ref(REV/"pilot-006/source.sqlite")
    assert ["2028-02","North",12,3,4.0] in read(REV/"f3-independent-seal-001/gold.json")["groups"]
    start=int(time());end=start+7200
    claim=[TENANT,"information",ITEM+"/fact",1]
    evidence=[TENANT,"evidence",ITEM+"/source",1]
    body=STATEMENT.encode()
    md=dict(tenant=TENANT,knowledge_id=ITEM,content_revision=1,claim_ref=claim,content_digest="sha256:"+sha256(body).hexdigest(),
            scope=list(SCOPE),evidence_refs=[evidence],effective_from=start,effective_until=end,policy_epoch=1)
    evidence_bytes=canonical(dict(source=source,presealed=verified,version=1,scope="February 2028 / North / local only"))
    with closing(sqlite3.connect(AUTH)) as db,db:
        db.executescript((ROOT/"src/eaief/knowledge/authority.sql").read_text("utf8"))
        for r,raw in [(claim,body),(evidence,evidence_bytes)]:
            db.execute("INSERT INTO source_objects VALUES(?,?,?,?,?,?,?,1)",(*r,canonical(SCOPE),sha256(raw).hexdigest(),raw))
    write(BASE/"fixture.json",dict(producer=ROLES["author"],fixture_id=ITEM,body=STATEMENT,metadata=md,source=source,gold=verified,
          candidate=ref(CANDIDATE),scope=SCOPE,roles=ROLES,windows={"from":datetime.fromtimestamp(start,timezone.utc).isoformat(),
          "until":datetime.fromtimestamp(end,timezone.utc).isoformat()},limits={"items":1,"content_versions":1,"external_delivery":0,"external_cost":0},
          cleanup="Publish only the exact independently verified and accepted digest. The author/custodian then records withdrawal, denies new reads and restores only against current authority."))


def enroll(role):
    f=read(BASE/"fixture.json")
    assert time()<f["metadata"]["effective_until"]
    token=token_hex(32)
    secret=Ed25519PrivateKey.generate()
    private=KEYS/(role+".bin")
    assert not private.exists()
    private.write_bytes(win32crypt.CryptProtectData(canonical({"token":token,"key":secret.private_bytes_raw().hex()}),role,None,None,None,1))
    pub=secret.public_key().public_bytes_raw()
    with closing(sqlite3.connect(AUTH)) as db,db:
        db.execute("INSERT INTO principals VALUES(?,?,?,?,?,?,?)",(sha256(token.encode()).hexdigest(),TENANT,role,role,f["metadata"]["effective_until"],1,pub))
        db.execute("INSERT INTO native_scope VALUES(?,?,?,?,1)",(TENANT,role,role,canonical(SCOPE)))
    return write(BASE/(role+"-custody.json"),dict(operator=OPERATOR[role],role=role,accepted_at=now(),fixture=ref(BASE/"fixture.json"),
         candidate=f["candidate"],source=f["source"],assigned_scope="Only the registered content digest, local tenant, own transition and window.",
         window=f["windows"],public_key_sha256=sha256(pub).hexdigest(),secret_custody="Local CurrentUser-wrapped, separately provisioned test key."))


def step(role):
    f=read(BASE/"fixture.json")
    pointer=read(REV/"dispatch/current.json")["ledger"]
    grant=json.loads(content(pointer))["nodes"]["ENTRY-I-KNOWLEDGE"]
    assert grant["state"]=="ACCEPTED" and f["windows"]["from"] <= now() < f["windows"]["until"]
    record=json.loads(win32crypt.CryptUnprotectData((KEYS/(role+".bin")).read_bytes(),None,None,None,1)[1])
    service=KnowledgeService(ROOT/".runtime/verified",AUTH,STATE,record["token"])
    md=f["metadata"]
    proof_ref=None
    if role=="author":
        observed=service.feedback(md,STATEMENT.encode())
        assert observed==2
    elif role in ("verifier","business_approver"):
        kind="validation" if role=="verifier" else "approval"
        first=[TENANT,"validation",ITEM+"/verifier",1]
        proof_ref=first if role=="verifier" else [TENANT,"approval",ITEM+"/approver",1]
        previous=None if role=="verifier" else first
        prerequisite="author" if role=="verifier" else "verifier"
        assert read(BASE/(prerequisite+"-result.json"))["content_digest"]==md["content_digest"]
        assert sha256(STATEMENT.encode()).hexdigest()==md["content_digest"].split(":")[1]
        raw=canonical(dict(ref=proof_ref,issuer=TENANT+(":M09" if role=="verifier" else ":M10"),signer=role,
            binding="sha256:"+sha256(canonical(md)).hexdigest(),outcome="pass" if role=="verifier" else "approved",
            expires=md["effective_until"],validation_ref=previous))
        signature=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(record["key"])).sign(raw)
        with closing(sqlite3.connect(AUTH)) as db,db:
            db.execute("INSERT INTO attestations VALUES(?,?,?,?,?,?,1)",(*proof_ref,raw,signature))
        observed=service.transition(ITEM,1,2 if role=="verifier" else 3,"verified" if role=="verifier" else "accepted",proof_ref=proof_ref)
        assert observed==(3 if role=="verifier" else 4)
    elif role=="publisher":
        assert read(BASE/"business_approver-result.json")["content_digest"]==md["content_digest"]
        observed=service.transition(ITEM,1,4,"active")
        assert observed==5
    elif role=="reader":
        observed=service.read(ITEM,1,SCOPE).decode()
        assert observed==STATEMENT
        targets={name:BASE/(name+".sqlite") for name in ("search","workflow-cache")}
        for name,path in targets.items():
            initialize_projection(name,path)
        copies=KnowledgeConsumers(service,targets)
        for name in targets:
            assert copies.cache(name,ITEM,1,SCOPE)==md["content_digest"].split(":")[1]
            assert copies.read(name,ITEM,1,SCOPE).decode()==STATEMENT
        with closing(sqlite3.connect(targets["search"])) as source,closing(sqlite3.connect(BASE/"search-backup.sqlite")) as dest:
            source.backup(dest)
    elif role=="security":
        assert (BASE/"reader-result.json").exists()
        observed=service.transition(ITEM,1,5,"revoked",reason="Retire the registered synthetic reference claim")
        assert observed==6
        targets={name:BASE/(name+".sqlite") for name in ("search","workflow-cache")}
        copies=KnowledgeConsumers(service,targets)
        cleared=copies.invalidate(ITEM,1)
        for name in targets:
            assert cleared[name]["status"]=="cleared" and cleared[name]["rows_removed"]==1
        write(BASE/"withdrawal.json",dict(at=now(),cleared=cleared,impact=copies.impact(ITEM,1)))
    elif role=="custodian":
        assert (BASE/"security-result.json").exists()
        reader=json.loads(win32crypt.CryptUnprotectData((KEYS/"reader.bin").read_bytes(),None,None,None,1)[1])
        read_service=KnowledgeService(ROOT/".runtime/verified",AUTH,STATE,reader["token"])
        targets={name:BASE/(name+".sqlite") for name in ("search","workflow-cache")}
        copies=KnowledgeConsumers(read_service,targets)
        observed=copies.restore("search",BASE/"search-backup.sqlite")
        assert observed==0
        for name,path in targets.items():
            with closing(sqlite3.connect(path)) as db:
                assert db.execute("SELECT COUNT(*) FROM projection WHERE tenant=? AND knowledge_id=?",(TENANT,ITEM)).fetchone()==(0,)
    else:
        raise ValueError("Unknown lifecycle operation")
    return write(BASE/(role+"-result.json"),dict(operator=OPERATOR[role],role=role,observed=observed,observed_at=now(),
         content_digest=md["content_digest"],proof_ref=proof_ref,applied_ledger=pointer,candidate=f["candidate"]))


if __name__=="__main__":
    if sys.argv[1:]==["setup"]:
        setup()
    else:
        operation,role=sys.argv[1:]
        assert role in OPERATOR and operation in {"enroll","step"}
        print((enroll if operation=="enroll" else step)(role))
