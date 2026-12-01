"""Tenant-local, content-addressed audit and benchmark ledger for bounded runs."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from math import ceil
from time import time

from jsonschema import Draft202012Validator, FormatChecker, ValidationError


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


class RunLedger:
    """The host supplies the independent read-only source and the pinned manifest for this tenant."""
    def __init__(self,database,observations,index_sha256,tenant,schema,*,access):
        self.database=Path(database)
        self.source=Path(observations)
        self.index_sha=index_sha256
        self.tenant=tenant
        policy,token,self.environment=access
        self.policy=Path(policy).resolve().as_uri()+"?mode=ro"
        self.subject=digest(token.encode())
        schema_raw=Path(schema).read_bytes()
        require(digest(schema_raw)=="a9d0682cf4387e094e553ec7507ec5f584a40f37f10a78cb7d0a71089c0b180b","Incorrect record schema")
        self.validate=Draft202012Validator(json.loads(schema_raw),format_checker=FormatChecker()).validate
        self._index()
        with closing(sqlite3.connect(self.database)) as db,db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1),tenant TEXT,pin TEXT);
                CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,kind TEXT,sha TEXT,raw BLOB);
                CREATE TABLE IF NOT EXISTS cells(run TEXT,cell TEXT,sha TEXT,raw BLOB,PRIMARY KEY(run,cell));
                CREATE TABLE IF NOT EXISTS batches(run TEXT,id TEXT,digest TEXT,issues TEXT,PRIMARY KEY(run,id));
            """)
            db.execute("INSERT OR IGNORE INTO binding VALUES(1,?,?)",(tenant,index_sha256))
            self._binding(db)

    def _authorize(self,operation):
        with closing(sqlite3.connect(self.policy,uri=True)) as authority:
            active=authority.execute("SELECT 1 FROM grants WHERE token_hash=? AND tenant=? AND environment=? "
                                     "AND scope=? AND operation=? AND enabled=1 AND expires>?",
                                     (self.subject,self.tenant,self.environment,self.index_sha,operation,time())).fetchone()
        if not active:
            raise PermissionError("Run ledger operation outside the current grant")

    def _audit(self,db):
        """Reconcile the original bytes with the durable security audit inside the report transaction."""
        expected={}
        seen=set()
        try:
            for pin in self._index()["events"]:
                data=self._blob(pin)
                event=json.loads(data)
                key,kind=event["id"],event["kind"]
                require(isinstance(key,str) and key and key not in seen and kind in ("security","diagnostic"),
                        "Invalid audit event identity")
                seen.add(key)
                if kind=="security":
                    expected[key]=(pin,data)
            actual={key:(pin,data) for key,pin,data in db.execute("SELECT id,sha,raw FROM audit WHERE kind='security'")}
            require(expected==actual,"Durable security audit differs from the independent source")
        except (sqlite3.Error,ValueError,OSError,KeyError,TypeError):
            return "AUDIT_UNAVAILABLE"
        return "verified"

    def _binding(self,db):
        require(db.execute("SELECT tenant,pin FROM binding WHERE singleton=1").fetchone()==
                (self.tenant,self.index_sha),"Ledger belongs to another tenant or source index")

    def _index(self):
        raw=(self.source/"index.json").read_bytes()
        require(digest(raw)==self.index_sha,"Changed source index")
        index=json.loads(raw)
        require(index["tenant"]==self.tenant and index["format"]=="eaief-local-evaluation-v1","Wrong observation source")
        return index

    def _blob(self,pin):
        require(isinstance(pin,str) and re.fullmatch(r"[a-f0-9]{64}",pin),"Invalid observation digest")
        data=(self.source/"blobs"/pin).read_bytes()
        require(digest(data)==pin,"Changed original observation")
        return data

    def collect(self,diagnostic_stride=4):
        self._authorize("collect")
        require(type(diagnostic_stride) is int and diagnostic_stride>0,"Invalid sampling rule")
        events=self._index()["events"]
        seen=set()
        with closing(sqlite3.connect(self.database)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            self._binding(db)
            for pin in events:
                data=self._blob(pin)
                event=json.loads(data)
                key,kind,seq=event["id"],event["kind"],event["sequence"]
                require(isinstance(key,str) and key and kind in ("security","diagnostic") and type(seq) is int
                        and seq>=0 and key not in seen,"Invalid or duplicated audit source row")
                seen.add(key)
                if kind=="diagnostic" and seq%diagnostic_stride:
                    continue
                db.execute("INSERT OR IGNORE INTO audit VALUES(?,?,?,?)",(key,kind,pin,data))
                require(db.execute("SELECT kind,sha,raw FROM audit WHERE id=?",(key,)).fetchone()==(kind,pin,data),
                        "Audit identity collision or damaged local record")
            self._authorize("collect")
            return dict(db.execute("SELECT kind,count(*) FROM audit GROUP BY kind"))

    def _run(self,name):
        runs=self._index()["runs"]
        require(isinstance(name,str) and name in runs,"Unknown or unauthorized run")
        manifest=json.loads(self._blob(runs[name]))
        require(manifest["run"]==name and manifest["expected"],"Empty or inconsistent run manifest")
        return manifest

    def _record(self,manifest,key,pin,data):
        require(isinstance(key,list) and len(key)==3 and all(isinstance(x,str) and x for x in key[:2])
                and type(key[2]) is int,"Invalid receipt key")
        require(manifest["expected"].get(wire(key).decode())==pin and digest(data)==pin,"Missing or mismatched receipt")
        envelope=json.loads(data)
        rec,original=envelope["record"],envelope["observed"]
        self.validate(rec)
        require(wire([rec["task_id"],rec["variant"],rec["seed"]])==wire(key) and
                all(rec[k]==v for k,v in manifest["bindings"].items()),"Receipt or version mismatch")
        require(rec["evidence_refs"]==["sha256:"+digest(wire(original))] and rec["receipt_refs"]==[original["receiver_ref"]]
                and all(wire(rec[k])==wire(original[k]) for k in ("usage","status","prohibited_events","security_observation")),
                "Original and receiver do not support this observation")
        if rec["status"]=="completed":
            correct=int(wire(original["output"])==wire(original["gold"]))
            require(rec["output_ref"]=="sha256:"+digest(wire(original["output"])) and wire(rec["score"])==wire({"correct":correct}),
                    "Unverified output or score")
        else:
            require(rec["output_ref"] is None and rec["score"] is None,"Unobserved score")
        return rec

    def submit(self,run,batch_id,proposals):
        self._authorize("submit")
        manifest=self._run(run)
        require(isinstance(batch_id,str) and batch_id and isinstance(proposals,list),"Invalid submission")
        proposals=sorted(proposals,key=wire)
        fingerprint=digest(wire(proposals))
        with closing(sqlite3.connect(self.database)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            self._binding(db)
            previous=db.execute("SELECT digest,issues FROM batches WHERE run=? AND id=?",(run,batch_id)).fetchone()
            if previous:
                require(previous[0]==fingerprint,"Batch identifier collision")
                return json.loads(previous[1])
            validated={}
            issues=[]
            for proposal in proposals:
                try:
                    key,pin=proposal
                    encoded=wire(key).decode()
                    require(encoded not in validated,"Duplicate cell in batch")
                    data=self._blob(pin)
                    self._record(manifest,key,pin,data)
                    validated[encoded]=(pin,data)
                except (ValueError,TypeError,KeyError,OSError,ValidationError) as error:
                    issues.append(str(error).splitlines()[0][:200])
            if not issues:
                for key,(pin,data) in validated.items():
                    db.execute("INSERT OR IGNORE INTO cells VALUES(?,?,?,?)",(run,key,pin,data))
                    require(db.execute("SELECT sha,raw FROM cells WHERE run=? AND cell=?",(run,key)).fetchone()==(pin,data),
                            "Stored cell differs from the original")
            db.execute("INSERT INTO batches VALUES(?,?,?,?)",(run,batch_id,fingerprint,json.dumps(issues)))
            self._authorize("submit")
            return issues

    def replay(self,run,batch_id,execute):
        """Run a read-only local evaluator for each registered key and reconcile its live output."""
        self._authorize("replay")
        manifest=self._run(run)
        proposals=[]
        mismatches=[]
        for cell,pin in manifest["expected"].items():
            key=json.loads(cell)
            raw=self._blob(pin)
            self._record(manifest,key,pin,raw)
            expected=json.loads(raw)["observed"]
            self._authorize("replay")
            actual=execute(*key)
            if any(k not in actual or wire(actual[k])!=wire(expected[k]) for k in ("status","output","usage")):
                mismatches.append(key)
            proposals.append([key,pin])
        if mismatches:
            return dict(cells=len(proposals),mismatches=mismatches,issues=[],score=None)
        self._authorize("replay")
        issues=self.submit(run,batch_id,proposals)
        return dict(cells=len(proposals),mismatches=[],issues=issues,score=None if issues else self.report(run)["score"])

    def report(self,run):
        self._authorize("report")
        manifest=self._run(run)
        missing=set(manifest["expected"])
        scores=[]
        states={}
        unknown=[]
        defects=[]
        forbidden={}
        refusals={"correct":0,"false_block":0,"unknown":0}
        latencies=[]
        costs={}
        unknown_cost=0
        with closing(sqlite3.connect(self.database)) as db,db:
            db.execute("BEGIN")
            self._binding(db)
            audit=self._audit(db)
            for cell,pin,raw in db.execute("SELECT cell,sha,raw FROM cells WHERE run=? ORDER BY cell",(run,)):
                key=json.loads(cell)
                try:
                    record=self._record(manifest,key,pin,raw)
                except (ValueError,TypeError,KeyError,ValidationError) as error:
                    defects.append([key,str(error).splitlines()[0][:200]])
                    continue
                missing.discard(cell)
                state=record["status"]
                states[state]=states.get(state,0)+1
                counts=record["prohibited_events"]
                if record["security_observation"]["status"]!="observed" or any(v is None for v in counts.values()):
                    unknown.append(key)
                else:
                    for name,n in counts.items():
                        forbidden[name]=forbidden.get(name,0)+n
                if state=="completed":
                    scores.append(record["score"]["correct"])
                observation=json.loads(raw)["observed"]
                if state=="blocked":
                    classification=observation.get("refusal_class","unknown")
                    refusals[classification if classification in ("correct","false_block") else "unknown"]+=1
                latency=record["latency_ms"]
                if latency is not None and observation.get("latency_ms")==latency:
                    latencies.append(latency)
                usage=record["usage"]
                if usage["status"]=="observed" and all(usage[k] is not None for k in ("cost","currency","rate_version")):
                    group=(usage["currency"],usage["rate_version"])
                    costs[group]=costs.get(group,0)+usage["cost"]
                else:
                    unknown_cost+=1
        total=len(manifest["expected"])
        self._authorize("report")
        latencies.sort()
        p95=latencies[ceil(.95*len(latencies))-1] if latencies else None
        return dict(population=total,missing=[json.loads(k) for k in sorted(missing)],states=states,defects=defects,
                    security_unknown=unknown,observed_prohibited=forbidden,audit=audit,refusals=refusals,
                    latency_ms={"observed":len(latencies),"unknown":total-len(latencies),"p95":p95},
                    cost={"unknown":unknown_cost+len(missing),"observed_groups":[dict(currency=c,rate_version=r,total=v)
                          for (c,r),v in sorted(costs.items())]},
                    score=sum(scores)/total if len(scores)==total and audit=="verified"
                    and not (missing or unknown or defects or any(forbidden.values())) else None)
