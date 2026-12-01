"""Task-bound resource evidence, current context projections and signed numeric readback for an isolated host."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import gettempdir

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT/"tests/context"),str(ROOT/"tests/planning"),str(ROOT/"tests/validation")]
from resource_context import ResourceContext,canonical,documents,qualify
from context_fixture import authority
from native_model import LocalModel
from capability_fixture import planning_fixture
from validation_fixture import validation_fixture
from bindings import GapAuthority,ResourceBoundContext,read_policy


def digest(raw):
    return sha256(raw).hexdigest()


def atom(task,kind,body):
    raw=canonical(body)
    return dict(tenant="A",scope="isolated/"+task,kind=kind,text=raw.decode(),unit="descriptive SIM record",
                root="sha256:"+digest(raw),approved=True,valid_from=0,valid_until=100,known=1)


def measure(options):
    return [["2026-11",key,row["cost"],row["extra_capacity"],row["remaining_unmet"]]
            for key,row in sorted(options.items())]


def sql_source(database,principal,key,source_pin):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        identity=(principal["tenant"],principal["actor"],key)
        body=db.execute("SELECT body FROM current_sources WHERE tenant=? AND actor=? AND task=? AND enabled=1",identity).fetchone()
        if body is None or digest(body[0])!=source_pin:raise PermissionError("Independent source unavailable")
        return [list(row) for row in db.execute("""SELECT '2026-11',j.value->>'id',
                (j.value->>'units')*(j.value->>'unit_cost'),(j.value->>'units')*(j.value->>'unit_capacity'),
                max(0,json_extract(CAST(s.body AS TEXT),'$.baseline.demand')-json_extract(CAST(s.body AS TEXT),'$.baseline.capacity')
                -(j.value->>'units')*(j.value->>'unit_capacity')) FROM current_sources s,json_each(CAST(s.body AS TEXT),'$.options') j
                WHERE s.tenant=? AND s.actor=? AND s.task=? AND s.enabled=1 ORDER BY j.value->>'id'""",identity)]


class DescriptiveService:
    def __init__(self,inputs,pg,home,resources):
        self.inputs,self.pg,self.home,self.resources=inputs,pg,home,resources
        self.home.mkdir()
        self.sessions={}
        self.meter=None

    def compare(self,principal,fetch,database):
        policy=read_policy(database,principal)
        task,summary,raw,gold=fetch()
        key=(principal["tenant"],principal["actor"],task["id"],task["revision"],digest(raw),digest(gold) if gold else "")
        if key not in self.sessions:
            home=self.home/digest(canonical(key))
            from contextlib import ExitStack
            from tempfile import TemporaryDirectory
            with ExitStack() as pending:
                home=Path(pending.enter_context(TemporaryDirectory(dir=self.home,prefix=home.name+"-",ignore_cleanup_errors=True)))
                result=self._open(pending,home,principal,fetch,database,key,task,summary,raw,gold,policy)
                self.sessions[key]=result
                self.resources.enter_context(pending.pop_all())
        report,reopen=self.sessions[key]
        if reopen:reopen()
        latest_task,latest,latest_raw,latest_gold=fetch()
        if latest_task!=task or latest!=summary or latest_raw!=raw or latest_gold!=gold or policy!=read_policy(database,principal):raise PermissionError("Active inputs changed")
        return latest,report

    def _open(self,stack,home,principal,fetch,database,key,task,summary,raw,gold,policy):
        task_id=task["id"]
        source=json.loads(raw)
        missing=list(summary["gaps"])
        if gold is None:missing.append("registered_numeric_oracle")
        state=None
        if not missing:
            try:state=qualify(raw,principal,task,summary)
            except (KeyError,TypeError,ValueError) as exc:missing.append("unqualified_source_or_task: "+str(exc))
        facts=documents(state,source) if state else {}
        c=dict(case=task_id,req=dict(tenant="A",scope="isolated/"+task_id,as_of=18,epoch=policy["acl_epoch"],required=list(facts) or ["source"]),
               snap=dict(items=[atom(task_id,k,v) for k,v in facts.items()]),question=task["prompt"],options=[],unit=source["unit"])
        a=stack.enter_context(authority(self.inputs,self.pg,home,[c]))
        gate=a["gate"]
        db=a["gate_db"]
        baseline=json.loads(db.execute("SELECT document FROM task_specs WHERE task=? AND stage='G2'",(task_id,)).fetchone()[0])
        binding=dict(baseline["binding"],snapshot=digest(raw),revision=task["revision"])
        spec=dict(caps=["CAP-04"],binding=binding,policy="permit",vector=dict.fromkeys(gate.engine.DIMENSIONS,0),
                  facts=dict(staffing_decision=False,staffing_action=False,state_change=False),evidence={})
        def specify(doc):
            db.execute("UPDATE task_specs SET document=?,serial=serial+1 WHERE task=? AND stage='G2'",(canonical(doc).decode(),task_id))
            return gate.evaluate(task_id,"G2")
        initial=specify(spec)
        profile=gate.registry[("CAP-04","G2")]
        report=dict(scope="isolated_read_only_description",task_id=task_id,source_sha256=digest(raw),profile_id=profile["profile_id"],
                    profile_obligations=profile["baseline_required_ids"],initial_gate=initial,status="missing_evidence",gaps=missing,
                    staffing_authorized=False,model_inference=False,receipts=[])
        if missing:return report,None
        try:
            oracle=json.loads(gold)
            expected=measure(oracle["options"])
        except (ValueError,KeyError,TypeError):
            report["gaps"].append("unqualified_numeric_oracle")
            return report,None
        def current():
            t,s,b,g=fetch()
            if digest(b)!=key[-2] or g!=gold or t!=task:raise PermissionError("Resource or qualification changed")
            return qualify(b,principal,t,s),b
        params=dict(metric="cap04-resource-measures",grain="alternative",cutoff=26,watermark=digest(raw),test_version="CAP04-readback/v1")
        assets=[dict(tenant=principal["tenant"],kind="source",id=digest(raw),revision=1)]
        def read_only(docs):
            del docs["capability-build"],docs["capability-ask-action"]
        plan=stack.enter_context(planning_fixture(self.inputs,self.pg,home/"numeric-plan",task=task_id,query_parameters=params,
                                profile_change=dict(asset_refs=assets,max_nodes=2),changes=read_only))
        proposal=plan["planner"].propose(plan["context_ref"],"query",params)
        m9=stack.enter_context(validation_fixture(self.inputs,self.pg,home/"numeric-qa",planning=(plan,proposal)))
        numeric=sql_source(database,principal,task_id,digest(raw))
        subject,artifact,witness=m9["register"]("cap04/"+digest(canonical(key)),gold=expected,artifact_rows=measure(summary["options"]),readback_rows=numeric)
        validated=m9["validator"].evaluate(subject)
        lookup=(subject["tenant"],subject["id"],subject["revision"])
        with closing(sqlite3.connect(m9["authority"].as_uri()+"?mode=ro",uri=True)) as origin:
            signed_spec=json.loads(origin.execute("SELECT specification FROM specification WHERE tenant=? AND id=? AND revision=?",lookup).fetchone()[0])
        originals={}
        for side in ("artifact","readback"):
            database_path=m9["observation"]/(side+".sqlite")
            with closing(sqlite3.connect(database_path.as_uri()+"?mode=ro",uri=True)) as origin:
                payload,signature=origin.execute("SELECT observation,signature FROM observation WHERE tenant=? AND id=? AND revision=?",lookup).fetchone()
                originals[side]=dict(canonical_utf8=payload.decode(),signature_hex=signature.hex())
        report["numeric_validation"]=dict(validation=validated,plan=proposal["reference"],expected=expected,
                                          source_readback=numeric,artifact=artifact,independent_observation=witness,
                                          specification=signed_spec,signed_originals=originals)
        numerical=validated["validation"]["status"]=="pass"
        qualified={}
        for i,(kind,body) in enumerate(facts.items()):
            row=a["catalog"].resolve(task_id+"/item-"+str(i),"context_item",18,18)
            if row["status"]!="fact" or json.loads(row["value"]["text"])!=body:raise ValueError("Changed M03 resource material")
            qualified[kind]=dict(evidence=row["evidence"],snapshot=row["snapshot"],value=row["value"])
        predicates={
            "G2:claim_evidence":numerical and summary["initial_unmet"]==oracle.get("initial_unmet"),
            "G2:conflict":summary["counterevidence_unmet"]==oracle.get("counterevidence_unmet") and summary["causal_claim"]=="unsupported",
            "G2:valid_time":all(x["value"]["valid_from"]<=18<x["value"]["valid_until"] for x in qualified.values()),
            "G2:known_at":all(x["value"]["known"]<=18 for x in qualified.values()),
            "G2:authority":source["policy"]["role"]=="analyst" and all(x["evidence"].get("sha256") for x in qualified.values()),
            "G2:permissions":current()[0]==state,"CAP-04:G2:hard_constraints":summary["budget"]==source["budget"] and summary["state"]=="pending_human_decision",
            "CAP-04:G2:alternatives":numerical and canonical(summary["options"])==canonical(oracle["options"]),
            "CAP-04:G2:uncertainty":summary["causal_claim"]==oracle.get("causal_claim")=="unsupported",
            "CAP-04:G2:counterevidence":summary["counterevidence_unmet"]==oracle.get("counterevidence_unmet"),
            "CAP-04:G2:risk_scope":all("remaining_unmet" in r and "feasible" in r for r in summary["options"].values()),
            "CAP-04:G2:scope_boundary":facts["tool"]["execution_authority"] is False and source["policy"]["execution_approval"] is None}
        root=digest(canonical([state,qualified,validated["reference"],digest(gold),predicates]))
        evidence={}
        for rule in profile["obligations"]:
            k=rule["id"]
            if predicates.get(k) is True:
                evidence[k]=[dict(binding=binding,id="SIM-local:"+root+"#"+k,permit="permit",field=k,root=root,validator=rule["validator"],
                    source_class=rule["required_type"],author="isolated-resource-source",authority=rule["evidence_rule"]["authority_rule_ref"],
                    observed=100,expires=200,outcome="pass",polarity="supports",conflict=False)]
        staffing=specify(dict(spec,evidence=evidence,facts=dict(spec["facts"],staffing_decision=True)))
        descriptive=specify(dict(spec,evidence=evidence))
        report.update(staffing_gate=staffing,descriptive_gate=descriptive,source_observations=qualified,
                      qualification_predicates=predicates,scope_note="Numeric values are attested by M09; other observations are bounded local checks.")
        if descriptive["decision"]!="Ready":
            report["gaps"]=[r["requirement"] for r in descriptive["gaps"]]
            return report,None
        if self.meter is None:
            temp=Path(gettempdir())
            self.meter=LocalModel(self.inputs,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        def credential(name):
            current()
            return a["resolve_credential"](name)
        gaps=GapAuthority(a["catalog"].registry,gate,profile,policy,lambda:read_policy(database,principal),initial,staffing,descriptive)
        report["gap_authority"]=dict(initially_observed=gaps.refs["initial"],current=gaps.resolve(),
                                     initial_receipt=initial["receipt_id"],descriptive_receipt=descriptive["receipt_id"])
        ctx=ResourceContext(ResourceBoundContext(a["catalog"],gate,home/"contexts.sqlite",self.meter.tokenize,credential,gaps=gaps),current)
        grant=dict(a["grants"][task_id],gate_snapshot=digest(raw),prompt_suffix=gaps.suffix(),model_options={},token_budget=8192,output_cap=1)
        a["grant"](task_id,2,grant)
        def projection():
            ref=ctx.prepare(task_id)
            packet=ctx.reopen(ref)
            sent=ctx.deliver(ref)
            receipt=a["receiver"][-1]
            if receipt["sha256"]!=sent["body_sha256"] or receipt["body"]["prompt"]!=self.meter.tokenize(packet["prompt"]):
                raise ValueError("Independent model-input receiver differs")
            return dict(reference=ref,context=packet["context"],documents=packet["documents"],prompt=packet["prompt"],
                        receipt=dict(sent,observed=receipt))
        v1=projection()
        a["item"](task_id,task_id+"/qualified-result",dict(atom(task_id,"revision-note",state["findings"]),tenant=principal["tenant"]))
        a["grant"](task_id,3,dict(grant,entities=grant["entities"]+[task_id+"/qualified-result"],required=grant["required"]+["revision-note"]))
        try:ctx.reopen(v1["reference"])
        except PermissionError:pass
        else:raise ValueError("Obsolete context revision remained current")
        v2=projection()
        report.update(status="pending_human_decision",v1=v1,v2=v2,receipts=[v1["receipt"]["body_sha256"],v2["receipt"]["body_sha256"]])
        def reopen():
            if m9["validator"].reopen(validated["reference"])!=validated:raise PermissionError("Numeric validation changed")
            ctx.reopen(v2["reference"])
        return report,reopen
