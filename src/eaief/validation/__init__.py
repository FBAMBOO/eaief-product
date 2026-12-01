"""Compare registered matched-period artifacts with independent signed source readbacks at key level."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
from time import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


def pin(value):
    return sha256(rfc8785.dumps(value)).hexdigest()


def require(ok,reason):
    if not ok:raise ValueError(reason)


def read_row(path,query,values):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute(query,values).fetchone()


def keyed(rows):
    require(isinstance(rows,list) and 0<len(rows)<=10000,"Missing or unqualified measurements")
    by_key=defaultdict(list)
    for row in rows:
        require(isinstance(row,list) and len(row)==5 and isinstance(row[0],str) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])",row[0])
                and isinstance(row[1],str) and row[1].strip() and all(type(x) in (float,int) and isfinite(x) for x in row[2:]),"Unknown measurement")
        by_key[tuple(row[:2])].append(row[2:])
    return by_key


def compare(gold,artifact,received):
    truth,claim,witness=(keyed(r) for r in (gold,artifact,received))
    require(all(len(v)==1 for v in truth.values()),"Gold has ambiguous keys")
    delta=[]
    for key in sorted(truth.keys()|claim.keys()|witness.keys()):
        expected,emitted,observed=(mapping.get(key,[]) for mapping in (truth,claim,witness))
        if not (len(expected)==len(emitted)==len(observed)==1 and expected==emitted==observed):
            delta.append(dict(key=list(key),expected=expected,artifact=emitted,readback=observed))
    return delta,len(witness)


class Validator:
    def __init__(self,registry,authority_path,observation_path,ledger_path,read_plan,*,clock=None):
        self.registry=registry
        self.authority=Path(authority_path)
        self.observation=Path(observation_path)
        self.ledger=Path(ledger_path)
        self.read_plan=read_plan
        self.clock=clock or (lambda:int(time()))
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS validations(tenant TEXT,id TEXT,revision INTEGER,record BLOB NOT NULL,
                          PRIMARY KEY(tenant,id,revision))""")

    def _authorization(self,ref):
        self.registry._check("Ref",ref)
        require(ref["kind"]=="artifact" and type(ref["revision"]) is int,"Expected approved artifact")
        with self.registry._session() as (_,session):
            tenant,actor,role=session
        if tenant!=ref["tenant"] or role!="validator":raise PermissionError("Independent validation session required")
        record=self.registry.resolve(ref)
        key=(tenant,ref["id"],ref["revision"])
        row=read_row(self.authority,"SELECT specification,gold FROM specification WHERE tenant=? AND id=? AND revision=?",key)
        if not row:raise PermissionError("Specification unavailable for current subject")
        spec=json.loads(row[0])
        if (record.get("specification_sha256")!=pin(spec) or spec["subject_ref"]!=ref or spec["validator"]!=actor):
            raise PermissionError("Wrong specification or assigned validator")
        return spec,row[1],key

    def _inputs(self,key):
        rows={}
        for side in ("artifact","readback"):
            try:
                rows[side]=read_row(self.observation/(side+".sqlite"),
                    "SELECT observation,signature FROM observation WHERE tenant=? AND id=? AND revision=?",key)
            except sqlite3.Error:
                # An unreachable store is different from a queried source that confirms a row is absent.
                rows[side]=False
        return rows

    @staticmethod
    def _read(side,row,spec,now):
        require(bool(row),"Primary evidence missing")
        raw,signature=row
        obj=json.loads(raw)
        expected={"subject_ref","plan_digest","test_version","watermark","collected_at","status","rows","issuer"}
        if side=="readback":expected.add("artifact_sha256")
        require(isinstance(obj,dict) and set(obj)==expected and raw==rfc8785.dumps(obj),"Unqualified observations")
        issuer=spec["producer" if side=="artifact" else "observer"]
        require(obj["issuer"]==issuer and len(set((issuer,spec["validator"])))==2,"Unqualified source identity")
        key=bytes.fromhex(spec["public_keys"][issuer])
        Ed25519PublicKey.from_public_bytes(key).verify(signature,raw)
        require(all(obj[f]==spec[f] for f in ("subject_ref","plan_digest","test_version","watermark"))
                and type(obj["subject_ref"]["revision"]) is int and type(obj["collected_at"]) is int
                and spec["valid_from"]<=obj["collected_at"]<=now<spec["valid_until"] and obj["status"]=="observed",
                "Source version, subject, time or execution differs")
        require((pin(obj) if side=="artifact" else obj["artifact_sha256"])==spec["artifact_sha256"],"Object binding differs")
        return obj

    def evaluate(self,subject_ref):
        return self._evaluate(subject_ref,evaluated_at=None,store=True)

    def _evaluate(self,subject_ref,*,evaluated_at,store):
        spec,gold_raw,key=self._authorization(subject_ref)
        now=self.clock()
        require(type(now) is int,"Invalid trusted time")
        stamp=now if evaluated_at is None else evaluated_at
        rows=self._inputs(key)
        inputs={side:([sha256(row[0]).hexdigest(),sha256(row[1]).hexdigest()] if row else row) for side,row in rows.items()}
        refs=[]
        differences=[]
        n=0
        snapshots=[]
        status="inconclusive"
        reason="unverified inputs"
        try:
            gold=json.loads(gold_raw)
            require(spec["gold_sha256"]==pin(gold) and all(len(v)==1 for v in keyed(gold).values()),"Gold identity or keys unavailable")
            require(type(spec["valid_from"]) is int and type(spec["valid_until"]) is int and spec["valid_from"]<=now<spec["valid_until"],
                    "Specification outside its permitted window")
            identities={spec["producer"],spec["observer"],spec["validator"]}
            keys=[bytes.fromhex(spec["public_keys"][s]) for s in (spec["producer"],spec["observer"])]
            require(len(identities)==3 and all(isinstance(s,str) and s.strip() for s in identities) and
                    set(spec["public_keys"])=={spec["producer"],spec["observer"]} and len(set(keys))==2 and all(len(k)==32 for k in keys),
                    "Validation origin is not independent")
            plan=self.read_plan(spec["plan_ref"])
            require(plan["reference"]==spec["plan_ref"] and plan["reference"]["tenant"]==key[0] and plan["kind"]=="query"
                    and plan["plan"]["task_id"]==spec["task_id"] and plan["digest"]==spec["plan_digest"]
                    and plan["plan"]["parameter_values"]["watermark"]==spec["watermark"]
                    and plan["plan"]["parameter_values"]["test_version"]==spec["test_version"],"Wrong current plan or test")
            snapshots=plan["plan"]["snapshot_vector"]
            if spec["disposition"]=="run":
                artifact=self._read("artifact",rows["artifact"],spec,now)
                observed=self._read("readback",rows["readback"],spec,now)
                require(observed["collected_at"]>=artifact["collected_at"],"Readback predates artifact")
                refs=[dict(tenant=key[0],kind="evidence",revision=1,id=pin(record)) for record in (artifact,observed)]
                differences,n=compare(gold,artifact["rows"],observed["rows"])
                status="fail" if differences else "pass"
                reason="key-level mismatch" if differences else "all source keys and values matched"
            else:
                require(spec["disposition"] in ("not_run","not_applicable") and all(row is None for row in rows.values()),
                        "Disposition conflicts with source evidence or an unavailable witness")
                status=spec["disposition"]
                reason="independent specification disposition"
            require(self.read_plan(spec["plan_ref"])["digest"]==spec["plan_digest"],"Plan changed before validation")
        except (ValueError,TypeError,KeyError,InvalidSignature,PermissionError,sqlite3.Error) as exc:
            reason=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            status="inconclusive"
            n=0
            differences=[]
            refs=[]
        current,live_gold,_=self._authorization(subject_ref)
        if pin(current)!=pin(spec) or live_gold!=gold_raw or self._inputs(key)!=rows:
            status,reason,refs,differences,n="inconclusive","source changed during validation",[],[],0
        if type(spec["valid_until"]) is not int or self.clock()>=spec["valid_until"]:
            status,reason,refs,differences,n="inconclusive","test authorization window ended",[],[],0
        value=dict(keys=n,differences=len(differences),reason=reason)
        source=pin([subject_ref,pin(spec),sha256(gold_raw).hexdigest(),inputs])
        output=pin([value,status,differences,refs])
        ident="matched-validation/"+pin([source,output,stamp])
        ref=dict(tenant=key[0],kind="validation",id=ident,revision=1)
        val=dict(id=ident,tenant=key[0],task_id=spec["task_id"],criterion="matched-keyed-five-column",
            expected={"gold_sha256":spec["gold_sha256"]},actual=value,evidence_refs=refs,validator_version=spec["validator_version"],
            status=status,producer_ref=key[0]+":M09",subject_ref=subject_ref,test_version=spec["test_version"],revision=1,
            evaluated_at=datetime.fromtimestamp(stamp,timezone.utc).isoformat(),input_digest="sha256:"+source,output_digest="sha256:"+output,
            oracle_ref=dict(tenant=key[0],kind="artifact",revision=1,id="sha256:"+spec["gold_sha256"]),snapshot_vector=snapshots)
        self.registry._check("Validation",val)
        packet=dict(reference=ref,validation=val,differences=differences)
        if store:
            raw=rfc8785.dumps(packet)
            with closing(sqlite3.connect(self.ledger)) as db,db:
                db.execute("INSERT OR IGNORE INTO validations VALUES(?,?,1,?)",(key[0],ident,raw))
                require(db.execute("SELECT record FROM validations WHERE tenant=? AND id=? AND revision=1",(key[0],ident)).fetchone()==(raw,),
                        "Validation digest collision")
        return packet

    def reopen(self,reference):
        self.registry._check("Ref",reference)
        require(reference["kind"]=="validation" and type(reference["revision"]) is int and reference["revision"]==1,"Invalid validation reference")
        with self.registry._session() as (_,session):
            if session[0]!=reference["tenant"] or session[2]!="validator":raise PermissionError("Foreign validation session")
        row=read_row(self.ledger,"SELECT record FROM validations WHERE tenant=? AND id=? AND revision=1",(session[0],reference["id"]))
        if not row:raise PermissionError("Validation unavailable")
        stored=json.loads(row[0])
        stamp=int(datetime.fromisoformat(stored["validation"]["evaluated_at"]).timestamp())
        current=self._evaluate(stored["validation"]["subject_ref"],evaluated_at=stamp,store=False)
        if current["reference"]!=reference or rfc8785.dumps(current)!=rfc8785.dumps(stored):
            raise PermissionError("Validation no longer matches current independent evidence")
        return current
