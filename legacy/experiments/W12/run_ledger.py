"""Content-addressed local run ledger and durable, unsampled security audit for F0 fixtures."""
from contextlib import closing
import hashlib
import json
import sqlite3
from jsonschema.exceptions import ValidationError


def wire(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


class RunLedger:
    def __init__(self,path,validator,approved_manifests):
        self.path=path
        self.validate=validator.validate
        self.approved_manifests=dict(approved_manifests)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,kind,content BLOB);
                CREATE TABLE IF NOT EXISTS receipts(run,task,variant,seed INTEGER,sha256,PRIMARY KEY(run,task,variant,seed));
                CREATE TABLE IF NOT EXISTS runs(id PRIMARY KEY, manifest TEXT);
            """)

    def event(self,event,diagnostic_stride=4):
        kind=event["kind"]
        if kind not in ("security","diagnostic") or diagnostic_stride<1:
            raise ValueError("invalid audit policy")
        if kind=="diagnostic" and event["sequence"]%diagnostic_stride:
            return "sampled_out"
        data=wire(event)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            stored=db.execute("SELECT content FROM audit WHERE id=?",(event["id"],)).fetchone()
            if stored and stored[0]!=data:raise ValueError("audit identity collision")
            db.execute("INSERT OR IGNORE INTO audit VALUES(?,?,?)",(event["id"],kind,data))
        return "durable"

    def verify_cell(self,key,ref,manifest,objects):
        relative=wire(list(key)).decode()
        if ref!=manifest["expected"].get(relative):raise ValueError("unregistered observation")
        content=objects.get(ref)
        if not isinstance(content,bytes) or digest(content)!=ref:raise ValueError("missing or changed observation")
        evidence=json.loads(content);record=evidence["record"]
        self.validate(record)
        if [record["task_id"],record["variant"],record["seed"]]!=list(key):raise ValueError("observation key mismatch")
        if any(record[k]!=v for k,v in manifest["bindings"].items()):raise ValueError("wrong manifest or version")
        if not record["receipt_refs"] or not record["evidence_refs"]:raise ValueError("missing original references")
        raw=evidence["observed"]
        if record["evidence_refs"]!=["sha256:"+digest(wire(raw))]:raise ValueError("unbound raw observation")
        if raw["status"]!=record["status"] or raw["usage"]!=record["usage"]:raise ValueError("status or usage mismatch")
        if (raw["prohibited_events"]!=record["prohibited_events"] or raw["security_observation"]!=record["security_observation"]
                or record["receipt_refs"]!=[raw["receiver_ref"]]):
            raise ValueError("security or receiver mismatch")
        if record["status"]=="completed":
            if record["output_ref"]!="sha256:"+digest(wire(raw["output"])) or record["score"]!={"correct":int(raw["output"]==raw["gold"])}:
                raise ValueError("unverified score")
        elif record["score"] is not None or record["output_ref"] is not None:
            raise ValueError("score without completed observation")
        return record

    def report(self,run,manifest,objects,proposed=()):
        manifest_pin=digest(wire(manifest))
        if self.approved_manifests.get(run)!=manifest_pin:raise ValueError("unapproved manifest")
        if not manifest["expected"]:raise ValueError("empty expected population")
        defects=[];seen=set();states={};safety_unknown=[];scores=[]
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            stored=db.execute("SELECT manifest FROM runs WHERE id=?",(run,)).fetchone()
            if stored and stored[0]!=manifest_pin:raise ValueError("changed run manifest")
            db.execute("INSERT OR IGNORE INTO runs VALUES(?,?)",(run,manifest_pin))
            for key,ref in proposed:
                if key in seen:
                    defects.append([list(key),"duplicate submission"]);continue
                seen.add(key)
                try:self.verify_cell(key,ref,manifest,objects)
                except (ValueError,KeyError,ValidationError) as error:
                    defects.append([list(key),str(error)]);continue
                db.execute("INSERT OR IGNORE INTO receipts VALUES(?,?,?,?,?)",(run,*key,ref))
            accepted=set()
            for task,variant,seed,ref in db.execute("SELECT task,variant,seed,sha256 FROM receipts WHERE run=? ORDER BY task,variant,seed",(run,)):
                key=(task,variant,seed)
                try:record=self.verify_cell(key,ref,manifest,objects)
                except (ValueError,KeyError,ValidationError) as error:
                    defects.append([list(key),str(error)]);continue
                accepted.add(wire(list(key)).decode())
                states[record["status"]]=states.get(record["status"],0)+1
                if record["security_observation"]["status"]!="observed" or any(x is None for x in record["prohibited_events"].values()):
                    safety_unknown.append(list(key))
                if record["status"]=="completed":scores.append(record["score"]["correct"])
            missing=sorted(set(manifest["expected"])-accepted)
        complete=not (missing or defects or safety_unknown) and len(scores)==len(manifest["expected"])
        return dict(population=len(manifest["expected"]),accepted=len(accepted),missing=missing,defects=defects,
                    states=states,security_unknown=safety_unknown,score=sum(scores)/len(scores) if complete else None)
