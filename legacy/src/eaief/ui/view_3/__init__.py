"""Information Explorer: scoped records, bitemporal readback, proposals and version-bound adjudication."""
from contextlib import closing
import json
import sqlite3

from eaief.registry import digest
from eaief.ui import Stale


class InformationExplorer:
    descriptor=dict(id="U03",title="Information browser",columns={"id":"Subject","revision":"Version","state":"Status","summary":"Overview"},
        actions={"register_type":"Advance type registration","propose":"Submit an information proposal","mapping":"Semantic mapping","evidence":"Inspect source evidence",
                 "version_diff":"Compare source versions","resolve_conflict":"Resolve verified conflicts"},
        parameters={"resolve_conflict":{"root":"Selected evidence digest","reason":"Decision rationale"},
                    "mapping":{"as_of":"Effective time","known_at":"Knowledge time"},
                    "version_diff":{"as_of":"Effective time","known_at":"Earlier knowledge time"}})

    def __init__(self,resolve,decisions):
        self.resolve,self.decisions=resolve,decisions
        with closing(sqlite3.connect(decisions)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS choices(tenant TEXT,resource TEXT,source_pin TEXT,root TEXT,
                          reason TEXT,actor TEXT,PRIMARY KEY(tenant,resource,source_pin))""")

    @staticmethod
    def _at(parameters,defaults):
        result=[]
        if set(parameters)-{"as_of","known_at"}:raise ValueError("Unknown temporal parameter")
        for key,default in zip(("as_of","known_at"),defaults):
            n=parameters.get(key,default)
            if n=="":n=default
            if type(n) is str and n.isascii() and n.isdigit() and len(n)<=12:n=int(n)
            if type(n) is not int or not 0<=n<10**12:raise ValueError("A nonnegative temporal coordinate is required")
            result.append(n)
        return tuple(result)

    @staticmethod
    def _fact(item,when):
        with closing(item["relations"]()) as rel:
            return rel.evaluate(item["id"]+"/"+str(when[0])+"/"+str(when[1]),*item["terms"],*when)

    def _snapshot(self,p,access,db):
        registry=access["registry"]
        items={}
        with registry._session() as (native,session):
            if session[0]!=p["tenant"]:raise PermissionError("Foreign information registry")
            for key,obj in access["types"].items():
                try:registry._permit(native,session,"register_type",key)
                except ValueError:continue
                rec=native.execute("SELECT revision,status FROM type_revision WHERE tenant=? AND kind=? AND version=? ORDER BY revision DESC LIMIT 1",
                                   (p["tenant"],key,obj["schema_version"])).fetchone()
                items["type/"+key]=dict(id="type/"+key,revision=1+(rec[0] if rec else 0),state=rec[1] if rec else "partial",
                                         summary={"schema_digest":obj["schema_digest"],"version":obj["schema_version"]})
            for key,proposal in access["proposals"].items():
                try:
                    registry._permit(native,session,"read",key)
                    registry._ref(native,session,proposal["source_ref"])
                    for ref in proposal["evidence_refs"]:registry._ref(native,session,ref)
                except ValueError:continue
                rec=native.execute("SELECT max(revision) FROM information_revision WHERE tenant=? AND id=?",(p["tenant"],key)).fetchone()[0]
                items["proposal/"+key]=dict(id="proposal/"+key,revision=1+(rec or 0),state="assertion" if rec else "partial",
                                             summary={"type":proposal["type"],"revision":rec})
        for key,item in access["relations"].items():
            fact=self._fact(item,item["at"])
            if not fact["roots"]:continue
            source=digest([key,item["at"],fact])
            choice=db.execute("SELECT root FROM choices WHERE tenant=? AND resource=? AND source_pin=?",(p["tenant"],key,source)).fetchone()
            row=dict(id="relation/"+key,revision=1+int(digest([source,choice[0] if choice else None]).removeprefix("sha256:")[:12],16),
                     state="adjudicated" if choice else "partial" if fact["status"]=="conflict" else fact["status"],
                     summary={"as_of":item["at"][0],"known_at":item["at"][1],"source_status":fact["status"],
                              "independent_roots":len(fact["roots"]),"selection":choice[0] if choice and access["evidence"] else None})
            items[row["id"]]=row
        return items

    def list(self,p):
        with closing(sqlite3.connect(self.decisions)) as db:
            return list(self._snapshot(p,self.resolve(p),db).values())

    def execute(self,p,operation,record_id,revision,parameters):
        with closing(sqlite3.connect(self.decisions,timeout=20)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            access=self.resolve(p)
            row=self._snapshot(p,access,db).get(record_id)
            if not row or operation not in access["operations"]:raise PermissionError("Unavailable information operation")
            if type(revision) is not int or revision!=row["revision"]:raise Stale()
            category,key=record_id.split("/",1)
            registry=access["registry"]
            if operation=="register_type" and category=="type" and not parameters:
                stages=("proposed","validated","registered")
                if revision>len(stages):raise ValueError("Type is already registered")
                value=dict(access["types"][key],revision=revision,status=stages[revision-1],approved_revision=revision if revision==3 else None)
                result=dict(revision=registry.register(value),status=value["status"],schema_digest=value["schema_digest"])
            elif operation=="propose" and category=="proposal" and not parameters:
                info=registry.propose(key,access["proposals"][key])
                checked=registry.read_information(key,info["revision"])
                result=dict(id=key,revision=checked["revision"],status=checked["epistemic_status"],source_digest=digest(checked))
            elif category=="relation":
                item=access["relations"][key]
                when=self._at(parameters,item["at"]) if operation in ("mapping","version_diff") else item["at"]
                current=self._fact(item,when)
                if not current["roots"]:raise PermissionError("Current sources unavailable")
                if operation=="mapping":
                    result=dict(as_of=when[0],known_at=when[1],status=current["status"],value=current["value"],
                                roots=current["roots"] if access["evidence"] else len(current["roots"]))
                elif operation=="version_diff":
                    latest=self._fact(item,item["at"])
                    result=dict(from_status=current["status"],to_status=latest["status"],from_value=current["value"],to_value=latest["value"],
                                added=len(set(latest["roots"])-set(current["roots"])),removed=len(set(current["roots"])-set(latest["roots"])))
                elif operation=="evidence" and access["evidence"] and not parameters:
                    result=dict(as_of=when[0],known_at=when[1],witnesses=current["witnesses"],roots=current["roots"])
                elif operation=="resolve_conflict" and access["evidence"] and set(parameters)=={"root","reason"}:
                    selected,reason=parameters["root"],parameters["reason"]
                    if current["status"]!="conflict" or selected not in current["roots"] or not isinstance(reason,str) or not 1<=len(reason.strip())<=500:
                        raise ValueError("A current conflict, original root and reason are required")
                    source=digest([key,item["at"],current])
                    previous=db.execute("SELECT root,reason,actor FROM choices WHERE tenant=? AND resource=? AND source_pin=?",(p["tenant"],key,source)).fetchone()
                    if previous and previous!=(selected,reason,p["actor"]):raise Stale()
                    db.execute("INSERT OR IGNORE INTO choices VALUES(?,?,?,?,?,?)",(p["tenant"],key,source,selected,reason,p["actor"]))
                    result=dict(status="adjudicated",root=selected,reason=reason,actor=p["actor"],scope="current_evidence_set",source_status="conflict")
                else:raise PermissionError("Evidence access not delegated")
                if self._fact(item,when)!=current:raise Stale()
                final=self.resolve(p)
                if not final["evidence"] and (operation in {"resolve_conflict","evidence"} or access["evidence"]):raise PermissionError("Source evidence access changed")
            else:raise ValueError("Command arguments or target type invalid")
            return {"summary":result}
