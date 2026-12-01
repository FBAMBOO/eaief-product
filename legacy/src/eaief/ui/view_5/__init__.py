"""Plan drafts and independent artifact review. Authority and backend clients are provisioned by the host."""
from contextlib import closing
from hashlib import sha256
import sqlite3

from eaief.ui import Stale


class PlanReview:
    descriptor=dict(id="U05",title="Planning and review",columns={"id":"Plan","revision":"Version","state":"Status","summary":"Summary"},
        actions={"propose_query":"Generate query plan","propose_engineering":"Generate engineering plan","propose_action":"Draft decision",
                 "validate":"Independent verification","impact":"View impact","preview_sql":"View the SQL under review","ci_report":"Build CI report"},
        parameters={"propose_action":{"quantity":"Proposed quantity (1–10)"}})

    def __init__(self, resolve, coordination):
        self.resolve=resolve
        self.coordination=coordination
        with closing(sqlite3.connect(coordination)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS workspace_lock(id INTEGER PRIMARY KEY)")

    @staticmethod
    def _head(env, kind, tenant):
        planner=env["planner"]
        with planner.contexts.catalog.registry._session() as (_,session):
            if session[0]!=tenant: raise PermissionError("Delegated tenant changed")
            actor=session[1]
        ref=dict(tenant=tenant,kind="plan",id=env["task"]+"/"+kind)
        planner.contexts.reopen(env["context_ref"])
        with closing(sqlite3.connect(planner.ledger)) as db:
            head=db.execute("SELECT MAX(revision) FROM proposals WHERE tenant=? AND actor=? AND id=?",
                            (tenant,actor,ref["id"])).fetchone()[0]
        return planner.reopen(dict(ref,revision=head)) if head else None

    def list(self, principal):
        access=self.resolve(principal)
        rows=[]
        for kind in access["kinds"]:
            head=self._head(access,kind,principal["tenant"])
            rows.append(dict(id=kind,revision=1+(head["reference"]["revision"] if head else 0),state="draft" if head else "partial",
                             summary={"task":access["task"],"plan_sha256":head["digest"] if head else None}))
        return rows

    def execute(self, principal, operation, record_id, revision, parameters):
        return {"summary":self._apply(principal,operation,record_id,revision,parameters)}

    def _apply(self,principal,operation,record_id,revision,parameters):
        with closing(sqlite3.connect(self.coordination,timeout=120)) as lock,lock:
            lock.execute("BEGIN IMMEDIATE")
            access=self.resolve(principal)
            if record_id not in access["kinds"] or operation not in access["operations"]:
                raise PermissionError("Operation unavailable")
            head=self._head(access,record_id,principal["tenant"])
            if type(revision) is not int or revision!=1+(head["reference"]["revision"] if head else 0):
                raise Stale()
            if not isinstance(parameters,dict): raise ValueError("Invalid input")
            planner=access["planner"]
            if operation=="propose_"+record_id:
                args=access["params"][record_id]
                if record_id=="action":
                    if set(parameters)!={"quantity"}: raise ValueError("Quantity required")
                    n=parameters["quantity"]
                    if isinstance(n,str) and n.isascii() and n.isdigit(): n=int(n)
                    args={"quantity":n}
                elif parameters: raise ValueError("Unregistered plan arguments")
                head=planner.propose(access["context_ref"],record_id,args)
                result=dict(plan_sha256=head["digest"],reference=head["reference"],state="draft",approval="required")
                if record_id=="action": result["decision"]={"parameters":head["plan"]["parameters"],"expected_effect":head["plan"]["expected_effect"]}
                return result
            if not head or parameters: raise ValueError("A current registered plan is required")
            plan=head["plan"]
            if operation=="impact":
                return dict(plan_sha256=head["digest"],order=head["order"],affected=plan.get("impact_refs",plan.get("asset_refs",[plan.get("target_ref")])),
                            checks=plan.get("test_refs",[]),approval="required")
            if operation=="preview_sql" and record_id=="query":
                result=access["queries"].execute(head["reference"])
                if result["status"]!="ok" or not result.get("sql_sha256"):
                    raise ValueError("Source query could not be validated")
                template=access["template"].read_bytes()
                if sha256(template).hexdigest()!="cbbc967e088a758e90f2bb73c2a433a9da160daebef37931ea11528a997674a4":
                    raise ValueError("Unrecognized query template")
                return dict(sql=template.decode("utf8"),dialect=plan["dialect"],parameters=plan["parameter_values"],
                            plan_sha256=head["digest"],observed=result)
            if operation=="ci_report" and record_id=="engineering":
                build=access["engineering"].build(head["reference"])
                manifest=build["manifest"]
                return dict(build=build["id"],plan_sha256=manifest["plan_sha256"],ci_sha256=manifest["verified_sha256"],
                            outputs=sorted(manifest["outputs"]),base_commit=manifest["base_commit"])
            if operation=="validate" and record_id=="query":
                if head["digest"]!=access["subject_plan"]: raise ValueError("Content changed; separate review required")
                result=access["validator"].evaluate(access["subject"])
                return dict(reference=result["reference"],status=result["validation"]["status"],actual=result["validation"]["actual"])
            raise PermissionError("Operation not available for this plan")
