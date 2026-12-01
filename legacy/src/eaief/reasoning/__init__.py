"""Issue and re-open source-bound M06 certificates for deterministic matched-window rate/mix."""
from collections import defaultdict
from contextlib import closing
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from time import monotonic

import rfc8785


TABLES={"work_fact":("work_id","employee_id","work_date","work_mode","units"),
        "time_fact":("time_id","employee_id","work_date","work_mode","hours"),
        "employee_dim":("employee_id","team","valid_from","valid_until")}
PROCEDURE="cbbc967e088a758e90f2bb73c2a433a9da160daebef37931ea11528a997674a4"


def root_hash(rows):
    raw=json.dumps(rows,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    return "sha256:"+sha256(raw).hexdigest()


def artifact(value):
    return "sha256:"+sha256(rfc8785.dumps(value)).hexdigest()


def require(flag,message):
    if not flag:
        raise ValueError(message)


class Insufficient(Exception):
    pass


class Reasoner:
    def __init__(self,contexts,verified,source_database,ledger):
        self.contexts=contexts
        self.source=Path(source_database).resolve().as_uri()+"?mode=ro"
        sql=(Path(verified)/"F11/input_v1/pilot/query_sqlite.sql").read_bytes()
        require(sha256(sql).hexdigest()==PROCEDURE,"Unqualified reasoning procedure")
        self.query=sql.decode()
        self.ledger=Path(ledger)
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS certificates(tenant TEXT,id TEXT,revision INTEGER,body BLOB NOT NULL,"
                       "PRIMARY KEY(tenant,id,revision))")

    def issue(self,context_ref,parameters,*,claim="association",timeout_ms=2000):
        return self._certificate(context_ref,parameters,claim,timeout_ms,save=True)

    def _certificate(self,context_ref,parameters,claim,timeout_ms,*,save):
        require(isinstance(parameters,dict) and set(parameters)=={"m1","m2","cutoff"} and
                all(isinstance(parameters[m],str) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])",parameters[m])
                    for m in ("m1","m2")) and parameters["m1"]<parameters["m2"] and
                type(parameters["cutoff"]) is int and 1<=parameters["cutoff"]<=31,"Invalid matched windows")
        require(claim in ("association","causal","recommendation") and type(timeout_ms) is int and 0<=timeout_ms<=5000,
                "Unqualified claim or compute budget")
        packet=self.contexts.reopen(context_ref)
        context=packet["context"]
        require(context["compression"]["strategy"]=="full","A complete authorized premise and counterevidence context is required")
        tenant=context["tenant"]
        docs=packet["documents"]
        premises=[d for d in docs if d["kind"] in TABLES]
        contrary=[d["evidence_ref"] for d in docs if d["kind"]=="counterevidence"]
        roots={d["kind"]:d["root"] for d in premises}
        deadline=monotonic()+timeout_ms/1000
        result={"association":None,"groups":[],"causal":None,"recommendation":None}
        try:
            if len(premises)!=3 or set(roots)!=set(TABLES):
                raise Insufficient("missing_or_ambiguous_premise")
            if contrary or context["conflict_refs"] or context["unresolved_gap_refs"]:
                raise Insufficient("counterevidence_or_gap")
            if timeout_ms==0:
                raise Insufficient("timeout")
            with closing(sqlite3.connect(self.source,uri=True)) as source,source:
                source.execute("BEGIN")
                source.set_progress_handler(lambda:int(monotonic()>=deadline),100)
                native={}
                for name,fields in TABLES.items():
                    shape=[r[1] for r in source.execute("PRAGMA table_info("+name+")")]
                    if shape!=list(fields):
                        raise Insufficient("source_schema")
                    native[name]=source.execute("SELECT * FROM "+name+" ORDER BY 1,2,3").fetchall()
                    if root_hash(native[name])!=roots[name]:
                        raise Insufficient("premise_material_changed")
                self._check_grain(native,parameters,deadline)
                groups=[list(r) for r in source.execute(self.query,parameters)]
                decomposition=self._decompose(groups,parameters)
                if monotonic()>=deadline:
                    raise Insufficient("timeout")
                result.update(association=decomposition,groups=groups)
            reason="matched_deterministic_relation" if claim=="association" else "claim_outside_arithmetic"
        except Insufficient as exc:
            reason=str(exc)
        except sqlite3.OperationalError as exc:
            reason="timeout" if "interrupted" in str(exc) else "source_unavailable"
        # Reopening consults M05 and M03 again and checks every currently delegated source atom.
        if self.contexts.reopen(context_ref)["semantic_sha256"]!=packet["semantic_sha256"]:
            raise PermissionError("Premise authority changed during calculation")
        if result["association"] is not None:
            with closing(sqlite3.connect(self.source,uri=True)) as source:
                source.execute("BEGIN")
                source.set_progress_handler(lambda:int(monotonic()>=deadline),100)
                try:
                    if any(root_hash(source.execute("SELECT * FROM "+name+" ORDER BY 1,2,3").fetchall())!=roots[name] for name in TABLES):
                        reason="premise_material_changed"
                except sqlite3.OperationalError as exc:
                    reason="timeout" if "interrupted" in str(exc) else "source_unavailable"
            if monotonic()>=deadline:
                reason="timeout"
            if reason not in ("matched_deterministic_relation","claim_outside_arithmetic"):
                result.update(association=None,groups=[])
        outcome="supported" if reason=="matched_deterministic_relation" else "inconclusive"
        key="matched-rate-mix/"+artifact([context_ref,packet["semantic_sha256"],parameters,claim,timeout_ms,roots,contrary,result,reason]).split(":")[1]
        ref=lambda kind,identity:{"tenant":tenant,"kind":kind,"id":identity,"revision":1}
        parameter_pin=artifact(parameters)
        certificate=dict(id=key,tenant=tenant,revision=1,task_id=context["task_id"],
                         premise_refs=[d["evidence_ref"] for d in premises] or [context_ref],method_version="matched-rate-mix/1",
                         parameter_digest=parameter_pin,parameters_ref=ref("artifact",parameter_pin),
                         procedure_ref=ref("artifact","sha256:"+PROCEDURE),result_ref=ref("artifact",artifact(result)),
                         scope=context["scope"],counterevidence_refs=contrary,outcome=outcome,producer_ref=tenant+":M06",
                         applicability_condition={"op":"and","args":[{"op":"eq","path":"environment","value":"SIM"},
                             {"op":"eq","path":"claim","value":"association"}]})
        self.contexts.catalog.registry._check("ReasoningCertificate",certificate)
        record=dict(certificate=certificate,result=result,reason=reason,roots=roots,context_ref=context_ref,
                    parameters=parameters,claim=claim,timeout_ms=timeout_ms,context_pin=packet["semantic_sha256"])
        # Retain the certificate and replayable parameter/result artifacts as a single immutable transaction.
        if save:
            body=rfc8785.dumps(record)
            with closing(sqlite3.connect(self.ledger)) as db,db:
                db.execute("INSERT OR IGNORE INTO certificates VALUES(?,?,1,?)",(tenant,key,body))
                stored=db.execute("SELECT body FROM certificates WHERE tenant=? AND id=? AND revision=1",(tenant,key)).fetchone()
                require(stored[0]==body,"Certificate identifier collision")
        return dict(reference=ref("certificate",key),certificate=certificate,result=result,reason=reason)

    def reopen(self,reference):
        require(isinstance(reference,dict) and set(reference)=={"tenant","id","kind","revision"} and
                reference["kind"]=="certificate" and type(reference["revision"]) is int and reference["revision"]==1,"Invalid certificate reference")
        with closing(sqlite3.connect(self.ledger)) as db:
            row=db.execute("SELECT body FROM certificates WHERE tenant=? AND id=? AND revision=?",
                           (reference["tenant"],reference["id"],reference["revision"])).fetchone()
        if not row:raise PermissionError("Certificate unavailable")
        record=json.loads(row[0])
        fresh=self._certificate(record["context_ref"],record["parameters"],record["claim"],record["timeout_ms"],save=False)
        expected_key=artifact([record["context_ref"],record["context_pin"],record["parameters"],record["claim"],
            record["timeout_ms"],record["roots"],record["certificate"]["counterevidence_refs"],record["result"],record["reason"]])
        if (fresh["reference"]!=reference or reference["id"]!="matched-rate-mix/"+expected_key.split(":")[1]
                or record["certificate"]!=fresh["certificate"] or record["result"]!=fresh["result"]):
            raise PermissionError("Certificate invalidated by changed authority or source")
        return fresh

    @staticmethod
    def _check_grain(native,parameters,deadline):
        periods={parameters["m1"],parameters["m2"]}
        valid=defaultdict(list)
        for employee,team,start,end in native["employee_dim"]:
            if not all(isinstance(s,str) and s for s in (employee,team,start,end)) or start>=end:
                raise Insufficient("invalid_dimension")
            try:
                if date.fromisoformat(start).isoformat()!=start or date.fromisoformat(end).isoformat()!=end:
                    raise Insufficient("invalid_dimension")
            except ValueError as exc:
                raise Insufficient("invalid_dimension") from exc
            valid[employee].append((start,end))
        grains=[]
        for name in ("work_fact","time_fact"):
            keys=set()
            daily=defaultdict(float)
            for _,employee,day,mode,number in native[name]:
                if monotonic()>=deadline:raise Insufficient("timeout")
                if not all(isinstance(v,str) and v.strip() for v in (employee,mode)):
                    raise Insufficient("unknown_grain")
                if not isinstance(day,str):
                    raise Insufficient("invalid_date")
                if mode!="production" or day[:7] not in periods:continue
                try:when=date.fromisoformat(day)
                except ValueError as exc:raise Insufficient("invalid_date") from exc
                if when.day>parameters["cutoff"]:continue
                if type(number) not in (int,float) or not math.isfinite(number) or number<0:
                    raise Insufficient("unknown_measure")
                if sum(a<=day<b for a,b in valid[employee])!=1:raise Insufficient("ambiguous_dimension")
                keys.add((employee,day))
                daily[employee,day]+=number
            if name=="time_fact" and any(hours<=0 for hours in daily.values()):
                raise Insufficient("zero_or_unknown_denominator")
            grains.append(keys)
        if not grains[0] or grains[0]!=grains[1]:
            raise Insufficient("unmatched_fact_grain")

    @staticmethod
    def _decompose(rows,parameters):
        months=defaultdict(dict)
        for month,team,units,hours,_ in rows:
            if hours is None or hours<=0:raise Insufficient("zero_or_unknown_denominator")
            months[month][team]=(Fraction(str(units)),Fraction(str(hours)))
        old,new=months[parameters["m1"]],months[parameters["m2"]]
        if not old or set(old)!=set(new):raise Insufficient("incomparable_groups")
        h0=sum(h for _,h in old.values())
        h1=sum(h for _,h in new.values())
        rate=mix=Fraction(0)
        for team,(u,h) in old.items():
            u1,hnew=new[team]
            rate+=hnew/h1*(u1/hnew-u/h)
            mix+=(hnew/h1-h/h0)*(u/h)
        return dict(rate=str(rate),mix=str(mix),delta=str(rate+mix))
