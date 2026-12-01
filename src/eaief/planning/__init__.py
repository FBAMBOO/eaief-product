"""Compose registered SIM capabilities into immutable, revocable typed proposals."""
from contextlib import closing
from graphlib import CycleError,TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path,PurePosixPath
import sqlite3
from time import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
from eaief.approval import _consistent,digest


CAPS=("read-source","compare","build","ask-action")
KINDS={"query":("QueryPlan",2),"engineering":("EngineeringPlan",3),"action":("ActionIntent",4)}
EFFECTS=dict(zip(CAPS,("read","read","file_write","draft")))


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def verify_refs(value,tenant):
    if isinstance(value,list):
        for item in value:verify_refs(item,tenant)
    elif isinstance(value,dict):
        if set(value)=={"kind","id","revision","tenant"}:
            require(value["tenant"]==tenant and type(value["revision"]) is int,"Unqualified resource reference")
        else:
            for item in value.values():verify_refs(item,tenant)


class Planner:
    def __init__(self,contexts,ledger_path,*,approval_source=None,budget_ledger=None):
        self.contexts=contexts
        self.ledger=Path(ledger_path)
        self.approval_source=Path(approval_source).resolve() if approval_source is not None else None
        self.budget=budget_ledger
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS proposals(tenant TEXT,actor TEXT,id TEXT,revision INTEGER,
                semantic_sha256 TEXT NOT NULL,record BLOB NOT NULL,PRIMARY KEY(tenant,actor,id,revision))""")

    def _build(self,context_ref,kind,parameters):
        require(isinstance(kind,str) and kind in KINDS and isinstance(parameters,dict),"Invalid typed proposal")
        packet=self.contexts.reopen(context_ref)
        c=packet["context"]
        task,tenant,actor=c["task_id"],c["tenant"],c["subject_ref"]
        require(c["compression"]["strategy"]=="full" and c["scope"]["environment"]=="SIM","Unqualified scope")
        docs={}
        for row in packet["documents"]:
            name=row["kind"]
            if name!="plan-profile" and not name.startswith("capability-"):continue
            try:body=json.loads(row["text"])
            except (TypeError,ValueError) as exc:raise ValueError("Unreadable source registration") from exc
            require(name not in docs and isinstance(body,dict) and row["root"]=="sha256:"+digest(body),
                    "Missing, duplicate or changed source registration")
            docs[name]=(body,row["evidence_ref"])
        require("plan-profile" in docs,"No current profile")
        profile=docs["plan-profile"][0]
        expected=dict(tenant=tenant,actor=actor,task=task,environment="SIM",purpose=c["scope"]["purpose"])
        require(all(profile.get(k)==v for k,v in expected.items()),"Profile belongs to a different principal or task")
        self.contexts.catalog.registry._check("Scope",c["scope"])
        type_name,n=KINDS[kind]
        require(type(profile.get("max_nodes")) is int and n<=profile["max_nodes"]<=4,"Plan exceeds source quota")
        if self.budget is not None:
            accounts=self.budget.inspect()["accounts"]
            quota=[a["capacity"]-a["held"]-a["spent"] for a in accounts if a["unit"]=="proposal_nodes"]
            require(len(quota)==1 and quota[0]>=n,"Workflow capacity unavailable")
        tools={}
        edges={}
        for index,name in enumerate(CAPS[:n]):
            supplied=docs.get("capability-"+name)
            require(supplied and supplied[0].get("status")=="available","Capability unavailable: "+name)
            tool=supplied[0].get("contract")
            self.contexts.catalog.registry._check("ToolContract",tool)
            require(tool["id"]==name and tool["tenant"]==tenant and type(tool["revision"]) is int and
                    tool["producer_ref"]==tenant+":M07" and tool["effect"]==EFFECTS[name] and
                    tool["auth_scope"]==dict(domain="fixture-skill",purpose=c["scope"]["purpose"],environment="SIM",task=task,actor=actor)
                    and type(tool["timeout_ms"]) is int and 0<tool["timeout_ms"]<=5000 and tool["risk"]=="local-synthetic",
                    "Untrusted capability descriptor")
            required_input=dict(type="object",properties={"parameters":{"type":"object"}},required=["parameters"],additionalProperties=False)
            required_output=dict(type="object",properties={"proposal":{"type":"object"}},required=["proposal"],additionalProperties=False)
            require(tool["input_schema"]==required_input and tool["output_schema"]==required_output
                    and tool["postconditions"]==["result:"+name] and tool["idempotency"]=="content-digest"
                    and tool["source_commit_capability"]=="none" and tool["status_supported"] is False
                    and tool["compensation_supported"] is False,"Unqualified capability methods")
            deps=tool["preconditions"]
            require(len(set(deps))==len(deps) and set(deps)<=set(CAPS[:n]) and
                    (index==0 or CAPS[index-1] in deps),"Missing prerequisite")
            edges[name]=deps
            tools[name]=dict(revision=tool["revision"],digest=digest(tool),evidence_ref=supplied[1],effect=tool["effect"],
                             timeout_ms=tool["timeout_ms"],requires=deps,produces=tool["postconditions"])
        try:order=list(TopologicalSorter(edges).static_order())
        except CycleError as exc:raise ValueError("Cyclic capability graph") from exc
        plan=dict(task_id=task,environment="SIM",scope=c["scope"])
        if kind=="query":
            base=profile["query_parameters"]
            require(isinstance(base,dict) and set(parameters)==set(base) and type(parameters.get("cutoff")) is int
                    and 1<=parameters["cutoff"]<=31 and all(k=="cutoff" or digest(v)==digest(base[k]) for k,v in parameters.items()),
                    "Unsupported query parameter or source boundary")
            require(profile["dialect"] in ("sqlite","duckdb") and type(profile["max_rows"]) is int and 0<profile["max_rows"]<=10000
                    and type(profile["timeout_ms"]) is int and 0<profile["timeout_ms"]<=5000,"Unqualified read limits")
            plan.update(snapshot_vector=c["snapshot_vector"],asset_refs=profile["asset_refs"],metric_refs=profile["metric_refs"],
                grain=profile["grain"],joins=[],filters=[],parameter_values=parameters,dialect=profile["dialect"],
                max_rows=profile["max_rows"],timeout_ms=profile["timeout_ms"],read_only=True,validation_refs=[])
        elif kind=="engineering":
            require(not parameters and profile["release_target"]=="isolated-worktree","Engineering target unavailable")
            allowed=profile["allowed_paths"]
            require(isinstance(allowed,list) and all(isinstance(p,str) and p and not PurePosixPath(p).is_absolute()
                    and ".." not in PurePosixPath(p).parts and ":" not in p and "\\" not in p and p not in (".","./") for p in allowed),
                    "Unqualified worktree location")
            for field in ("repo_ref","base_commit","artifact_kinds","allowed_paths","impact_refs","test_refs","release_target"):
                plan[field]=profile[field]
        else:
            require(set(parameters)=={"quantity"} and type(parameters["quantity"]) is int and 1<=parameters["quantity"]<=10,
                    "Unsupported action draft parameter")
            plan.update(capability_ref=dict(tenant=tenant,kind="capability",id="ask-action",revision=tools["ask-action"]["revision"]),
                target_ref=profile["target_ref"],expected_target_version=profile["target_version"],parameters=parameters,
                expected_effect={"draft":"append-marker","target":profile["target_ref"]["id"]},
                idempotency_key=digest([context_ref,task,parameters,tools]),risk_vector=profile["risk_vector"],
                recovery_mode="manual",recovery_plan_ref=profile["recovery_plan_ref"])
        verify_refs(plan,tenant)
        self.contexts.catalog.registry._check(type_name,plan)
        self.contexts.catalog.registry._check("Cmd_propose_plan",{"proposal":{"kind":kind,kind:plan}})
        if self.contexts.reopen(context_ref)["semantic_sha256"]!=packet["semantic_sha256"]:
            raise PermissionError("Authorization changed while composing")
        return dict(kind=kind,plan=plan,order=order,capabilities=tools),tenant,actor,packet["semantic_sha256"]

    def propose(self,context_ref,kind,parameters):
        body,tenant,actor,context_pin=self._build(context_ref,kind,parameters)
        source=dict(context_ref=context_ref,parameters=parameters,context_pin=context_pin,body=body)
        semantic=digest(source)
        fn_id=body["plan"]["task_id"]+"/"+kind
        key=(tenant,actor,fn_id)
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            last=db.execute("SELECT revision,semantic_sha256,record FROM proposals WHERE tenant=? AND actor=? AND id=? ORDER BY revision DESC LIMIT 1",key).fetchone()
            if last and last[1]==semantic:
                require(last[2]==rfc8785.dumps(source),"Stored plan differs from pinned native input")
                revision=last[0]
            else:
                revision=last[0]+1 if last else 1
                db.execute("INSERT INTO proposals VALUES(?,?,?,?,?,?)",(*key,revision,semantic,rfc8785.dumps(source)))
        ref=dict(tenant=tenant,kind="plan",id=fn_id,revision=revision)
        return dict(reference=ref,digest=digest([ref,semantic]),**body)

    def reopen(self,reference):
        require(isinstance(reference,dict) and set(reference)=={"tenant","kind","id","revision"} and reference["kind"]=="plan"
                and type(reference["revision"]) is int and reference["revision"]>0,"Invalid plan reference")
        with self.contexts.catalog.registry._session() as (_,session):
            tenant,actor,_=session
        require(tenant==reference["tenant"],"Plan is outside this tenant")
        with closing(sqlite3.connect(self.ledger)) as db:
            row=db.execute("SELECT revision,semantic_sha256,record FROM proposals WHERE tenant=? AND actor=? AND id=? ORDER BY revision DESC LIMIT 1",
                           (tenant,actor,reference["id"])).fetchone()
        if not row or row[0]!=reference["revision"]:raise PermissionError("Plan superseded or unavailable")
        source=json.loads(row[2])
        require(digest(source)==row[1],"Stored plan digest mismatch")
        body,_,_,pin=self._build(source["context_ref"],source["body"]["kind"],source["parameters"])
        require(rfc8785.dumps(body)==rfc8785.dumps(source["body"]) and pin==source["context_pin"],"Plan authority changed")
        with closing(sqlite3.connect(self.ledger)) as db:
            head=db.execute("SELECT max(revision) FROM proposals WHERE tenant=? AND actor=? AND id=?",(tenant,actor,reference["id"])).fetchone()
        require(head[0]==reference["revision"],"Plan superseded during read")
        return dict(reference=reference,digest=digest([reference,row[1]]),**body)

    def approval_matches(self,reference,request,approval,signatures):
        """Read the nominated W02 policy and verify the fixture's three signatures without submitting an effect."""
        packet=self.reopen(reference)
        if self.approval_source is None or packet["kind"]!="action":return False
        plan=packet["plan"]
        try:
            req,app=digest(request),digest(approval)
            if (not _consistent(request,approval,req,int(time())) or request["tenant"]!=reference["tenant"]
                or request["operation"]!=packet["digest"] or request["target"]!=plan["target_ref"]["id"]
                or str(request["revision"])!=plan["expected_target_version"] or request["params"]!=plan["parameters"]):
                return False
            with closing(sqlite3.connect(self.approval_source.as_uri()+"?mode=ro",uri=True)) as db:
                state=db.execute("SELECT epoch,revision,enabled,requester,approver,executor FROM approval_policy WHERE tenant=? AND target=?",
                                 (request["tenant"],request["target"])).fetchone()
                revoked=db.execute("SELECT 1 FROM approval_withdrawal WHERE tenant=? AND target=? AND approval_sha256=?",
                                   (request["tenant"],request["target"],app)).fetchone()
            if revoked or not state or state[:3]!=(request["epoch"],request["revision"],1):return False
            for key,role,msg in zip(state[3:],("requester","approver","executor"),(request,approval,dict(approval=app,request=req))):
                Ed25519PublicKey.from_public_bytes(key).verify(signatures[role],rfc8785.dumps(msg))
            return self.reopen(reference)["digest"]==packet["digest"]
        except (ValueError,TypeError,KeyError,sqlite3.Error,InvalidSignature,PermissionError):
            return False
