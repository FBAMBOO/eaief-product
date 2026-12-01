"""Read authoritative paired stage receipts, scoped waivers, budget reservations and the native M05 projection."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import json
import sqlite3
import sys
import runpy
from tempfile import TemporaryDirectory, gettempdir

ROOT=Path(__file__).resolve().parents[4]
INPUTS=ROOT/".runtime/verified"
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context"),str(INPUTS/"F11/f1/p04")]
from eaief.context import ContextService
from eaief.context.description import describe
from eaief.context.revisions import compare as compare_contexts
from eaief.gates.profiles import encoded
from context_fixture import authority
from native_model import LocalModel
import gate as original
import run as fixture


def main(output):
    output.mkdir(parents=True,exist_ok=False)
    checks=[]
    evidence={}
    def check(case,what,actual,expected):
        checks.append(dict(case=case,test=what,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected: raise AssertionError(checks[-1])
    def denied(case,what,fn):
        try:fn()
        except (PermissionError,ValueError): blocked=True
        else:blocked=False
        check(case,what,blocked,True)
    samples=json.loads((ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json").read_bytes())
    sample=next(c for c in samples if c["case"]=="2812b1e774dc20")
    task=sample["case"]
    temp=Path(gettempdir());pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    meter=LocalModel(INPUTS,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    with TemporaryDirectory(prefix="eaief-descriptive-",ignore_cleanup_errors=True) as scratch:
        work=Path(scratch)
        with authority(INPUTS,pg,work,[sample]) as env:
            service=env["gate"]
            clock=[100]
            service.clock=lambda:clock[0]
            native=ContextService(env["catalog"],service,work/"context.sqlite",meter.tokenize,env["resolve_credential"])
            ref=native.prepare(task,sample["question"],"reference")
            base=native.reopen(ref)
            compare=service.evaluate(task,"G2")
            b=original.Binding(**dict(compare["binding"],stage="G1"))
            source=fixture.fixture(["CAP-02"],"G1",dict.fromkeys(original.DIMENSIONS,3),b)
            doc={k:v for k,v in source.items() if k not in ("binding","registry")}|{"binding":asdict(b)}
            key=b.tenant,b.subject,b.task,b.stage
            db=env["gate_db"]
            row=db.execute("SELECT token_hash,tenant,subject,task FROM grants WHERE stage='G2'").fetchone()
            db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(*row,"G1"))
            def store(values):
                db.execute("""INSERT INTO task_specs VALUES(?,?,?,?,1,?) ON CONFLICT(tenant,subject,task,stage)
                   DO UPDATE SET serial=serial+1,document=excluded.document""",(*key,encoded(values)))
            def evaluate():return service.evaluate(task,"G1")
            floor=original.select(service.registry,doc["caps"],"G1")
            required=next(k for k,r in floor.items() if r["level"]=="hard" and k in doc["evidence"])
            complete=deepcopy(doc)
            store(complete)
            check("T-AC05-P","fully qualified comparison stage",evaluate()["decision"],"Ready")
            missing=deepcopy(doc);missing["evidence"].pop(required)
            store(missing)
            report=evaluate()
            check("T-AC05-P","hard source absent",report["decision"],"Blocked")
            gap=next(g for g in report["gaps"] if g["requirement"]==required)
            check("T-AC05-P","hard gap diagnostics",all(gap.get(k) for k in ("reason","impact","owner","resolution")),True)
            denied("T-AC05-P","blocked hard prerequisite produces no conditional report",lambda:describe(native,ref,"G1"))
            store(complete)
            check("T-AC05-P","restored version reopens stage",[evaluate()["decision"],evaluate()["reopened"]],["Ready",True])
            store(missing)
            check("T-AC05-R","withdrawn evidence opens hard requirement on next read",evaluate()["decision"],"Blocked")
            check("T-AC05-R","no model receiver calls while blocked",len(env["receiver"]),0)
            rule=deepcopy(next(iter(floor.values())))
            rule.update(id="current-conditional-reason",level="soft",origin="dynamic",dependencies=[],alternatives=[],
                        condition={"op":"const","value":True},soft_waiver_rule_ref="sim-description")
            rule["source_constraints"]["field"]=rule["id"]
            def with_rule(new):
                document=deepcopy(doc)
                document["obligations"]={new["id"]:dict(binding=asdict(b),author="researcher",validator="SIM-policy-steward",verified=True,rule=new)}
                return document
            for label,variant,reason in (("cycle",dict(dependencies=[rule["id"]]),"dependency_cycle"),
                                          ("unknown alternative",dict(alternatives=[["absent"]]),"unresolved_dependency")):
                store(with_rule(rule|variant))
                check("T-AC05-N",label,[evaluate()["decision"],evaluate()["reason"]],["Blocked",reason])
            store(with_rule(rule|dict(condition={"op":"exists","path":"absent-attribute"})))
            check("T-AC05-N","unknown condition prevents release",evaluate()["decision"],"Blocked")
            limited=with_rule(rule)
            limited["waivers"]=[dict(id="SIM-observation-only",requirement=rule["id"],rule="sim-description",binding=asdict(b),
                                 issuer="M10",expires=101,reversible=True,owner="SIM roster steward",
                                 assumption="Coverage remains unchanged over this synthetic comparison period.")]
            store(limited)
            denied("T-AC06-N","no descriptive operation in source",lambda:describe(native,ref,"G1"))
            limited["allowed_conditional_operations"]=["describe"]
            store(limited)
            partial=describe(native,ref,"G1")
            assumption,=partial["projection"]["assumptions"]
            check("T-AC06-P","native M05 source references retained",partial["projection"]["evidence_refs"],base["context"]["evidence_refs"])
            check("T-AC06-P","scope-limited output",[partial["original_status"],partial["allowed_operations"],partial["projection"]["tool_refs"]],["incomplete",["describe"],[]])
            check("T-AC06-P","statement and impact in typed context",[assumption["statement"],assumption["impact"]],
                  [limited["waivers"][0]["assumption"],rule["acceptance"]])
            check("T-AC06-P","current source waiver resolves",partial["source_records"][assumption["waiver_ref"]["id"]],limited["waivers"][0])
            check("T-AC06-P","declared caveat shown in delivered report",partial["output"]["assumptions"],[assumption["statement"]])
            current_gap,=partial["projection"]["unresolved_gap_refs"]
            check("T-AC06-P","native M04 gap carried into limited report",partial["source_records"][current_gap["id"]]["requirement"],rule["id"])
            for op in ("cause","allocate"):
                denied("T-AC06-N","limited report refuses "+op,lambda:describe(native,ref,"G1",operation=op))
            evidence["descriptive"]=partial
            clock[0]=101
            check("T-AC06-R","at exact waiver expiry",evaluate()["decision"],"Blocked")
            denied("T-AC06-R","reopened original ref after expiry",lambda:describe(native,ref,"G1"))
            check("T-AC06-R","no action/model effect during limited reports",len(env["receiver"]),0)
            budget=dict(calls=1,tokens=2,cost=1,bytes=4,duration=1)
            probe=dict(source="catalog-A",tenant=b.tenant,scope=b.scope,op="discover",permit="permit",query="definition",
                       fields=["metadata"],targets=[required],bounds=dict(calls=1,tokens=1,cost=1,bytes=3,duration=1),risk_reduction=1)
            missing["probe"]=dict(candidates=[probe,probe],max_rounds=2,no_progress=1,deadline=1,budget=budget)
            store(missing)
            evidence["process_budget_race"]=runpy.run_path(str(Path(__file__).with_name("discovery_race.py")))["exercise"](work,task,db,check)
            first=service.enrich(task,"G1")
            again=service.enrich(task,"G1")
            check("T-AC07-P","unfinished after bounded discovery",first["outcome"] in ("blocked","incomplete"),True)
            check("T-AC07-P","one actual reservation",first["used"]["calls"],1)
            check("T-AC07-R","restart reuses reservation and preserves budget",[again["reads"],again["used"]],[[],first["used"]])
            check("T-AC07-R","stage remains incomplete",evaluate()["decision"],"Blocked")
            value=next(d for d in base["documents"] if d["kind"]=="value")
            original_value=next(d for d in sample["snap"]["items"] if d["text"]==value["text"])
            entity=value["source_ref"]["id"]
            negation="Do not infer weekly limits from this daily observation."
            updated=dict(original_value,tenant="site_east",text="The daily register uses days. "+negation,unit="days")
            env["item"](task,entity,updated,2)
            denied("T-AC08-R","old context refuses delivery after authoritative revision",lambda:native.deliver(ref))
            new_ref=native.prepare(task,sample["question"],"reference")
            new=native.reopen(new_ref)
            check("T-AC08-P","each required atom has pinned registered source and selection reason",
                len(new["context"]["pinned_refs"]),len([r for r in new["context"]["selection_log"] if r["decision"]=="pinned" and r["reason"]]))
            check("T-AC08-P","complete scope, exact negation and revised unit survive compression",
                [negation in new["prompt"],updated["scope"] in new["prompt"],"days" in new["prompt"]],[True,True,True])
            comparison=compare_contexts(native,ref,base["context"],new_ref)
            old_new=next(r for r in comparison["changes"] if r["collection"]=="information_refs" and r["previous"] and r["previous"]["id"]==entity)
            check("T-AC08-R","specific changed atom and exact revisions",
                [old_new["reason"],old_new["previous"]["revision"],old_new["current"]["revision"]],["version_replaced",1,2])
            check("T-AC08-N","read-only audit can reconstruct selection and cause of invalidation",
                [comparison["changes"]==compare_contexts(native,ref,base["context"],new_ref)["changes"],"source_revision" in comparison["invalidators"]],[True,True])
            env["grant"](task,2,dict(token_budget=1))
            denied("T-AC08-N","required atoms exceeding budget cannot be sent",
                lambda:native.deliver(native.prepare(task,sample["question"],"reference")))
            check("T-AC08-N","no receiver call after withdrawal or tight budget",len(env["receiver"]),0)
            check("T-AC08-P","input tokens from native tokenizer; provider cost unobserved",
                [len(meter.tokenize(new["prompt"]))>1,new["context"]["visibility"]["cost_observation"]],[True,"unavailable"])
            evidence["context_diff"]=comparison
            evidence["hard_gap"]=gap
            evidence["discovery"]=[first,again]
            evidence["base_context"]=base["context"]
    for name,data in (("checks",checks),("native",evidence)):
        with (output/(name+".json")).open("x",encoding="utf8") as f:json.dump(data,f,ensure_ascii=False,indent=2)
    print(len(checks),"gate/context assertions")

if __name__=="__main__":main(Path(sys.argv[1]).resolve())
