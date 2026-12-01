"""Evaluation and operations for currently delegated run ledgers and deployment profiles."""
from contextlib import closing
import sqlite3
from uuid import uuid4

from eaief.ui import Stale
from eaief.observability import wire,digest
from ops.deploy.manager import Denied, PROFILES


class EvaluationOps:
    descriptor = dict(id="U09", title="Evaluation and operations", columns={"id":"Subject","revision":"Version","state":"Status","summary":"Summary"},
        actions={"manifest":"Run manifest","run_tests":"Rerun registered tests","tests":"Test results","differences":"Differences","cost":"Cost","trace":"Audit trail","health":"Source health",
                 "config_propose":"Propose a configuration","config_validate":"Validate configuration","config_activate":"Approve activation","backup":"Back up",
                 "restore_isolated":"Isolated recovery","verify_restore":"Verify recovery","restore_enable_traffic":"Approve switchover"},
        parameters={**{k:{"application_version":"Application version","schema_version":"Schema version","key_epoch":"Key generation","rolls_back_revision":"Version to restore (optional)"}
                       for k in ("config_propose","config_validate","config_activate")},
                    **{k:{"ref":"Backup or recovery credential digest"} for k in ("restore_isolated","verify_restore","restore_enable_traffic")}})

    def __init__(self, resolve):
        # A deployment supplies a principal-indexed resolver, with run/profile read grants and separate write grants.
        self.resolve = resolve

    def _records(self, p):
        access = self.resolve(p)
        for name, book in access["runs"].items():
            if book.tenant != p["tenant"]: raise PermissionError("Run tenant changed")
            report = book.report(name)
            yield "run/"+name, dict(id="run/"+name, revision=1+int(digest(wire(report))[:12],16), state="partial" if report["score"] is None else "verified",
                summary={"population":report["population"],"score":report["score"],"audit":report["audit"]}), (book, report)
        for profile, (service, keys) in access["profiles"].items():
            if service.tenant != p["tenant"]: raise PermissionError("Deployment tenant changed")
            # Snapshot the CAS revision; health performs authorization before it can leave this method.
            with closing(service._db()) as db:
                live = db.execute("SELECT revision FROM live WHERE tenant=? AND profile=?", (p["tenant"],profile)).fetchone()
            if not live: raise PermissionError("Unavailable profile")
            health = service.command(keys["health"],profile,"health",live[0],uuid4().hex)
            yield "profile/"+profile, dict(id="profile/"+profile, revision=1+live[0],state="active" if health["active"] else "partial",
                summary=health), (service, keys)

    def list(self, principal):
        return [row for _,row,_ in self._records(principal)]

    def execute(self, principal, operation, record_id, revision, parameters):
        return {"summary":self._apply(principal,operation,record_id,revision,parameters)}

    def _apply(self,principal,operation,record_id,revision,parameters):
        if not isinstance(parameters,dict): raise ValueError("Invalid parameters")
        for key,row,backend in self._records(principal):
            if key == record_id: break
        else: raise PermissionError("Record unavailable")
        if type(revision) is not int or row["revision"] != revision: raise Stale()
        name=key.split("/",1)[1]
        if key.startswith("run/"):
            if parameters: raise ValueError("Unexpected run argument")
            book,report=backend
            summaries={"tests":("population","states","score","missing"),"differences":("defects","security_unknown","observed_prohibited"),
                       "cost":("cost","latency_ms"),"trace":("audit","refusals"),"health":("audit","missing")}
            if operation == "manifest":
                result=dict(run=name,index_sha256=book.index_sha,bindings=book._run(name)["bindings"],population=report["population"])
            elif operation == "run_tests":
                result=book.replay(name,"workspace-"+uuid4().hex,self.resolve(principal)["runner"])
            elif operation == "trace":
                manifest=book._run(name)
                result=dict(audit=report["audit"],refusals=report["refusals"],cell_receipts=sorted(manifest["expected"].values()))
            elif operation in summaries: result={k:report[k] for k in summaries[operation]}
            else: raise PermissionError("Run operation unavailable")
            book._authorize("report")
            return result
        service,keys=backend
        if operation not in keys or operation not in self.descriptor["actions"]: raise PermissionError("Deployment operation unavailable")
        payload=None
        if operation in ("config_propose","config_validate","config_activate"):
            if set(parameters)-{"application_version","schema_version","key_epoch","rolls_back_revision"} or "application_version" not in parameters:
                raise ValueError("Invalid configuration fields")
            payload=dict(PROFILES[name])
            payload["application_version"]=parameters["application_version"]
            for field in ("key_epoch","schema_version","rolls_back_revision"):
                if parameters.get(field) not in (None,""):
                    value=parameters[field]
                    if type(value) is not int and not (isinstance(value,str) and value.isascii() and value.isdigit()):
                        raise ValueError("Invalid numeric field")
                    payload[field]=int(value)
        elif operation in ("restore_isolated","verify_restore","restore_enable_traffic"):
            if set(parameters)!={"ref"}: raise ValueError("Restore reference required")
            payload=parameters["ref"]
        elif parameters: raise ValueError("Unexpected deployment argument")
        try: return service.command(keys[operation],name,operation,revision-1,uuid4().hex,payload)
        except Denied as err:
            if str(err)=="STALE_REVISION": raise Stale() from err
            if str(err) in {"APPROVAL_REQUIRED","DENIED_OR_NOT_FOUND","SEPARATION_REQUIRED"}: raise PermissionError(str(err)) from err
            raise
