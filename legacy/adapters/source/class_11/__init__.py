"""Read a current local IAM decision with a distinct native delegation and policy anchor."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from time import time

from ..scoped import ScopedSource,Unavailable,resource


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def projection(root,event):
    tenant=event["delegated_tenant"]
    actor=event["delegated_principal"]
    key=event["source_key"]
    revision=event["source_revision"]
    grant=event.get("source_policy")
    if not isinstance(grant,dict) or key!=grant.get("resource") or not isinstance(grant.get("delegation"),str) or not grant["delegation"]:
        raise Unavailable("IAM resource is outside the delegated scope")
    try:
        with closing(sqlite3.connect(resource(root,"iam.sqlite").as_uri()+"?mode=ro",uri=True)) as db,db:
            db.execute("BEGIN")
            row=db.execute("SELECT body FROM authority_version WHERE tenant=? AND resource=? AND revision=?",
                           (tenant,key,revision)).fetchone()
            tip=db.execute("SELECT body FROM active_delegation WHERE tenant=? AND actor=? AND resource=?",
                           (tenant,actor,key)).fetchone()
            if not row or not tip:
                raise Unavailable("Native decision or current principal unavailable")
            if not isinstance(row[0],bytes):
                raise Unavailable("Native decision has no stable bytes")
            policy=json.loads(row[0])
            decision_digest=sha256(row[0]).hexdigest()
            head=json.loads(tip[0])
    except (ValueError,UnicodeError,sqlite3.Error,OSError) as exc:
        raise Unavailable("Native IAM source unavailable") from exc
    if not isinstance(policy,dict) or not isinstance(head,dict):
        raise Unavailable("Unrecognized source format")
    acl=policy.get("acl")
    epoch=policy.get("epoch")
    if (not isinstance(acl,list) or not all(isinstance(entry,str) and entry for entry in acl) or
            actor not in acl or policy.get("decision")!="allow" or type(epoch) is not int or epoch<=0 or
            type(head.get("epoch")) is not int or type(head.get("revision")) is not int or
            type(grant.get("policy_epoch")) is not int or head["epoch"]!=epoch or grant["policy_epoch"]!=epoch or
            head["revision"]!=revision or head.get("enabled") is not True or head.get("delegation")!=grant["delegation"] or
            type(head.get("expires")) is not int or head["expires"]<=time() or head.get("actor")!=actor or head.get("tenant")!=tenant):
        raise Unavailable("Native IAM decision unavailable, expired or superseded")
    pin=sha256(encode(acl)).hexdigest()
    if head.get("decision_sha256")!=decision_digest or head.get("acl_sha256")!=pin or grant.get("acl_sha256")!=pin:
        raise Unavailable("Source ACL digest disagrees with authority")
    return {"principal":actor,"tenant":tenant,"resource":key,"delegation":head["delegation"],"epoch":epoch,"policy_sha256":pin}


class IdentitySource(ScopedSource):
    def __init__(self,catalog,native_root):
        super().__init__(catalog,native_root,"S11",projection)

    def call(self,op,key=None,after=0,needle=""):
        if op=="close" or self.closed:
            return super().call(op,key,after,needle)
        uri=resource(self.root,"iam.sqlite").as_uri()+"?mode=ro"
        try:
            with closing(sqlite3.connect(uri,uri=True)) as witness:
                start=witness.execute("PRAGMA data_version").fetchone()
                result=super().call(op,key,after,needle)
                if witness.execute("PRAGMA data_version").fetchone()!=start:
                    raise Unavailable("Native authority changed during the read")
                return result
        except sqlite3.Error as exc:
            raise Unavailable("Native IAM state unavailable") from exc


def open_source(catalog,native_root):
    return IdentitySource(catalog,native_root)
