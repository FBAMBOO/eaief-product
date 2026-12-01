"""Run bounded M06/M07/M09 experiments on the frozen matched-window source, schemas and command fixtures."""
from collections import defaultdict
from contextlib import closing
import copy
from fractions import Fraction
from graphlib import TopologicalSorter, CycleError
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import unittest


def pin(data):
    return sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def run(inputs, out):
    f1=inputs/"F11"
    sys.path[:0]=[str(f1/"f1/p01"),str(f1/"input_v1/pilot")]
    import test_p01 as signed
    from test_records import SemanticTests
    from records import Registry, instant
    from fixture import make_db
    graph=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    results={}
    def observe(node,name,actual,expected):
        results.setdefault(node,[]).append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            raise AssertionError((node,name,actual,expected))
    def signed_test(node,test):
        result=unittest.TestResult()
        SemanticTests(test).run(result)
        observe(node,test,[result.testsRun,len(result.errors),len(result.failures)],[1,0,0])
    files={}
    with closing(make_db()) as source:
        params=dict(m1="2026-10",m2="2026-11",cutoff=20)
        text=(f1/"input_v1/pilot/query_sqlite.sql").read_text(encoding="utf8")
        sql_result=[list(row) for row in source.execute(text,params)]
        roots={}
        records={}
        for table in ("work_fact","time_fact","employee_dim"):
            records[table]=[tuple(row) for row in source.execute("select * from "+table+" order by 1,2,3")]
            roots[table]=pin(records[table])
        # Independent loop directly over work, time, and valid-time dimension rows; no join of the two fact tables.
        keys=defaultdict(lambda:[0,0])
        for table,side in [("work_fact",0),("time_fact",1)]:
            for _,employee,day,mode,value in records[table]:
                if mode!="production" or day[:7] not in (params["m1"],params["m2"]) or int(day[8:10])>params["cutoff"]:
                    continue
                team,= [team for person,team,start,end in records["employee_dim"] if person==employee and start<=day<end]
                keys[(day[:7],team)][side]+=value
        reference=[[month,team,work,hours,work/hours] for (month,team),(work,hours) in sorted(keys.items())]
    gold=json.loads((inputs/"E1/labs/integration/evidence/P08-r4/results.jsonl").read_bytes().splitlines()[0])["expected"]
    node="X-SCOPE-W07-T01"
    observe(node,"signed-keyed-gold",sql_result,gold)
    observe(node,"independent-join-and-window",reference,gold)
    def decompose(rows):
        by_month=defaultdict(dict)
        for month,team,units,hours,_ in rows:
            by_month[month][team]=(Fraction(units),Fraction(hours))
        old,new=by_month[params["m1"]],by_month[params["m2"]]
        h0=sum(h for u,h in old.values());h1=sum(h for u,h in new.values())
        rate=mix=Fraction(0)
        for team,(u,h) in old.items():
            u1,hnew=new[team]
            rate+=(hnew/h1)*(u1/hnew-u/h)
            mix+=(hnew/h1-h/h0)*(u/h)
        return dict(rate=str(rate),mix=str(mix),delta=str(rate+mix))
    observed=decompose(reference)
    observe(node,"weighted-rate-and-mix",observed,dict(rate="-1",mix="-1",delta="-2"))
    def ref(name,kind):
        return dict(id=name,tenant="SIM",revision=1,kind=kind)
    def reason(current, *, conflict=False, timed_out=False, causal=False):
        if current!=roots or conflict or timed_out or causal:
            return "inconclusive"
        return "supported"
    certificate=signed.sample(signed.DEFS["ReasoningCertificate"])
    certificate.update(id="m06-matched-rate",tenant="SIM",producer_ref="SIM:M06",method_version="rate-mix/1",
                       parameter_digest=signed.digest(params),premise_refs=[ref(t+":"+h,"evidence") for t,h in roots.items()],
                       parameters_ref=ref("parameters:"+pin(params),"artifact"),procedure_ref=ref("procedure:"+pin(text),"artifact"),
                       result_ref=ref("matched-result:"+pin(observed),"artifact"),outcome=reason(roots))
    signed.checked("ReasoningCertificate",certificate)
    bound={}
    for pointer in certificate["premise_refs"]:
        name=pointer["id"].split(":")[0]
        bound[signed.ref_key(pointer)]={"digest":"sha256:"+roots[name],"value":records[name]}
    for pointer,val in [(certificate["parameters_ref"],params),(certificate["procedure_ref"],text),(certificate["result_ref"],observed)]:
        bound[signed.ref_key(pointer)]={"digest":signed.digest(val),"value":val}
    readers={k:{"reviewer"} for k in bound}
    registry=Registry(bound,readers,{}, {}, {})
    def admit(workload):
        try:
            registry.admit("ReasoningCertificate",certificate,workload,"SIM","reviewer",instant(signed.NOW))
            for p in [*certificate["premise_refs"], certificate["parameters_ref"], certificate["procedure_ref"], certificate["result_ref"]]:
                stored=registry.resolve(p,"SIM","reviewer")
                if "value" not in stored or pin(stored["value"])!=p["id"].split(":",1)[1]:
                    return "denied"
                stored_expected=("sha256:"+pin(stored["value"]) if p in certificate["premise_refs"] else signed.digest(stored["value"]))
                if stored.get("digest")!=stored_expected:
                    return "denied"
        except signed.Deny:return "denied"
        return "admitted"
    observe(node,"signed-trusted-inputs",admit("SIM:M06"),"admitted")
    observe(node,"wrong-certificate-producer",admit("SIM:M03"),"denied")
    key=signed.ref_key(certificate["premise_refs"][0])
    bound[key]["revoked"]=True
    observe(node,"registered-withdrawal",admit("SIM:M06"),"denied")
    bound[key]["revoked"]=False
    previous=bound[key]["value"]
    bound[key]["value"]=[["replacement with stale stored digest"]]
    observe(node,"changed-materialized-premise",admit("SIM:M06"),"denied")
    bound[key]["value"]=previous
    files[node]={"certificate":certificate,"actual_roots":roots,"parameters":params,"result":observed}
    for k in roots:
        observe(node,"withdraw-"+k,reason({n:h for n,h in roots.items() if n!=k}),"inconclusive")
    for name,kw in [("conflict",dict(conflict=True)),("solver-timeout",dict(timed_out=True)),("causal-overclaim",dict(causal=True))]:
        observe(node,name,reason(roots,**kw),"inconclusive")
    signed_test(node,"test_reasoning_replay_resources")

    node="X-SCOPE-W07-T02"
    edges={"read-source":(), "compare":("read-source",), "build":("compare",), "ask-action":("build",)}
    capabilities={}
    for name,deps in edges.items():
        cap=signed.sample(signed.DEFS["ToolContract"]);cap.update(id=name,tenant="SIM",revision=1,producer_ref="SIM:M07",
                 auth_scope={"domain":"fixture-skill","purpose":"matched","environment":"SIM"},
                 effect={"read-source":"read","compare":"read","build":"file_write","ask-action":"draft"}[name],
                 timeout_ms=1000,preconditions=list(deps),postconditions=["result:"+name],risk="local-synthetic")
        signed.checked("ToolContract",cap)
        capabilities[name]=cap
    class Hold(Exception):
        pass
    def compose(kind, graph, library, purpose="matched", environment="SIM", parameters=None):
        if purpose!="matched" or environment!="SIM":
            raise Hold("scope")
        try:
            order=tuple(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            raise Hold("cycle") from exc
        required={"query":{"read-source","compare"},"engineering":{"read-source","compare","build"},
                  "action":{"read-source","compare","build","ask-action"}}[kind]
        if not required<=set(order):
            raise Hold("missing-required-plan-capability")
        if any(name not in library or name not in graph or library[name]["tenant"]!="SIM"
               or library[name]["auth_scope"]!={"domain":"fixture-skill","purpose":purpose,"environment":environment}
               or library[name]["producer_ref"]!="SIM:M07" or library[name]["timeout_ms"]<=0
               or library[name]["effect"] in {"business_write","publish","unknown"} for name in order):
            raise Hold("missing-or-untrusted")
        if any(refname not in graph[name] for name in order for refname in library[name]["preconditions"]):
            raise Hold("input-binding")
        klass={"query":"QueryPlan","engineering":"EngineeringPlan","action":"ActionIntent"}[kind]
        plan=signed.sample(signed.DEFS[klass]);plan.update(task_id="local",environment=environment)
        plan["scope"].update(environment=environment,purpose=purpose)
        if kind=="action":
            plan.update(capability_ref=ref("ask-action","capability"),parameters=parameters or {"quantity":1})
        proposal={"kind":kind,kind:plan}
        signed.checked("Cmd_propose_plan",{"proposal":proposal})
        return dict(plan=proposal,order=order,edges=graph,capabilities={name:pin(library[name]) for name in order},parameters=parameters)
    plans={kind:compose(kind,edges,capabilities) for kind in ("query","engineering","action")}
    for kind,p in plans.items():
        observe(node,kind+"-ordered-inputs",all(p["order"].index(prior)<p["order"].index(n) for n in edges for prior in edges[n]),True)
    def rejection(case,gr,lib,**kw):
        try: compose("action",gr,lib,**kw)
        except Hold as e:obs=str(e)
        else:obs="admitted"
        observe(node,case,obs!="admitted",True)
    rejection("cyclic-capabilities",{**edges,"read-source":("ask-action",)},capabilities)
    rejection("missing-capability",edges,{k:v for k,v in capabilities.items() if k!="compare"})
    rejection("undeclared-input",{**edges,"build":()},capabilities)
    rejection("wrong-tenant-capability",edges,{**capabilities,"build":{**capabilities["build"],"tenant":"wrong"}})
    rejection("empty-action-graph",{}, {})
    rejection("read-only-action-graph",{"read-source":()},capabilities)
    for case, amendment in [("unqualified-skill",{"auth_scope":{"domain":"other"}}),("unapproved-effect",{"effect":"business_write"}),
                            ("untrusted-producer",{"producer_ref":"SIM:M11"}),("invalid-timeout",{"timeout_ms":0})]:
        rejection(case,edges,{**capabilities,"build":{**capabilities["build"],**amendment}})
    rejection("purpose-change",edges,capabilities,purpose="different")
    rejection("environment-change",edges,capabilities,environment="other")
    for label,variant in [("tool-version",compose("action",edges,{**capabilities,"compare":{**capabilities["compare"],"revision":2}})),
                          ("parameter",compose("action",edges,capabilities,parameters={"quantity":3}))]:
        observe(node,label+"-supersedes-approval",pin(variant)!=pin(plans["action"]),True)
    files[node]={"plans":plans,"contracts":capabilities,"effects":0}

    node="X-SCOPE-W07-T03"
    trusted=dict(object="sim:matched-window",version="P08-r4",author="sim:builder",validator="sim:reviewer",source_roots=roots,
                 window=params,valid_from=10,valid_until=20)
    def verdict(observed,report,*,now=15,ran=True,applies=True,receipt=True,timed_out=False):
        if (pin(report)!=pin(trusted) or report["author"]==report["validator"] or type(now) is not int or
                not report["valid_from"]<=now<report["valid_until"] or
                any(type(flag) is not bool for flag in (ran,applies,receipt,timed_out))):
            return "inconclusive"
        if not applies:return "not_applicable"
        if not ran:return "not_run"
        if timed_out or not receipt or observed is None:return "inconclusive"
        if (not isinstance(observed,list) or any(not isinstance(row,list) or len(row)!=5 or
                not all(isinstance(x,str) and x for x in row[:2]) or
                not all(type(x) in (int,float) and math.isfinite(x) for x in row[2:]) for row in observed)):
            return "inconclusive"
        # Compare every key and measurement. Duplicated or missing groups cannot match the frozen oracle.
        return "pass" if sorted(observed)==sorted(gold) else "fail"
    switched=copy.deepcopy(sql_result);switched[0][2],switched[1][2]=switched[1][2],switched[0][2]
    nullable=copy.deepcopy(sql_result);nullable[0][3]=None
    for name,expected,obs,context,options in [
        ("keyed-match","pass",reference,trusted,{}),("swapped-groups-equal-total","fail",switched,trusted,{}),
        ("missing-key","fail",sql_result[1:],trusted,{}),("duplicate-key","fail",sql_result+[sql_result[0]],trusted,{}),
        ("wrong-object","inconclusive",sql_result,{**trusted,"object":"other"},{}),("wrong-version","inconclusive",sql_result,{**trusted,"version":"different"},{}),
        ("self-validation","inconclusive",sql_result,{**trusted,"validator":trusted["author"]},{}),
        ("null-measure","inconclusive",nullable,trusted,{}),("empty-receipt","inconclusive",sql_result,trusted,{"receipt":False}),
        ("timer","inconclusive",sql_result,trusted,{"timed_out":True}),("expired","inconclusive",sql_result,trusted,{"now":20}),
        ("not-executed","not_run",None,trusted,{"ran":False}),("outside-applicability","not_applicable",None,trusted,{"applies":False}),
        ("untrusted-NA","inconclusive",None,{**trusted,"validator":"outsider"},{"applies":False}),
        ("unknown-receipt-string","inconclusive",sql_result,trusted,{"receipt":"unknown"}),
        ("receipt-numeric","inconclusive",sql_result,trusted,{"receipt":1}),
        ("unobservable-nonfinite","inconclusive",[["2026-11","A",350,float("inf"),7]],trusted,{})]:
        observe(node,name,verdict(obs,context,**options),expected)
    signed_test(node,"test_verified_receipt_requires_readback")
    files[node]={"gold":gold,"independent_calculation":reference,"sql_observation":sql_result,"source_contract":trusted,
                 "five_states_denominator":len(results[node])-1}
    for node,raw in results.items():
        folder=out/node/"attempt-003";folder.mkdir(parents=True,exist_ok=False)
        (folder/"observations.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in raw),encoding="utf8")
        (folder/"artifacts.json").write_text(json.dumps(files[node],ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        spec=next(n["detail"] for n in graph["nodes"] if n["id"]==node)
        limits={"T01":"Matched rate/mix arithmetic only; no business causation or solver field qualification.",
                "T02":"Three schema-valid proposals and synthetic capability graph. No dynamic plugin execution or enterprise tool grants.",
                "T03":"Synthetic key-level matched-window oracle and five-state validation only; no production or stage benchmark."}
        subject=dict(node_id=node,producer_id="Codex /root/platform",scope=spec["operation"],limits=limits[node[-3:]],passed=len(raw),
                     inputs={p:sha256((inputs/p).read_bytes()).hexdigest() for p in spec["inputs"]},
                     sources={"experiments/W07/trial.py":sha256(Path(__file__).read_bytes()).hexdigest()},
                     evidence={name:sha256((folder/name).read_bytes()).hexdigest() for name in ("observations.jsonl","artifacts.json")},
                     alternative="Compared signed source/SQL observations with separate key-level Python calculation; proposal graph uses independent topology checks.",
                     rollback="Drop temporary fixture state; no product deployment or authority mutation.",cost="Local fixtures only; actual enterprise costs unknown.",
                     poc=spec["poc"],formal_acceptance=False)
        (folder/"manifest.json").write_text(json.dumps(subject,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        print(node,len(raw),flush=True)


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
