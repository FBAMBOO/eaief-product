"""Run CASE-01 or CASE-02 as synthetic engineering observations through the local product."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path[:0]=[str(HERE),str(ROOT),str(ROOT/"src"),*[str(ROOT/"tests"/name) for name in ("planning","context","registry","knowledge","validation")]]
from adapters.analytics import LocalSource, METRIC, SemanticQueries
from business import productivity
from rule_plan import propose as propose_rule, execute as execute_rule
from capability_fixture import encoded, pin, planning_fixture
from authority_fixture import NativeKnowledge, SCOPE
from case_session import ContextTrial, gated, post_task
from native_model import LocalModel
from validation_fixture import validation_fixture


def read(path):
    return json.loads(path.read_bytes())


def save(path,doc):
    with path.open("x",encoding="utf8",newline="\n") as f:
        json.dump(doc,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write("\n")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def refused(operation):
    try:operation()
    except (PermissionError, ValueError) as e:return dict(error=type(e).__name__,reason=str(e))
    raise AssertionError("The operation was accepted")


def candidate(inputs,home,task,result,owner):
    home.mkdir()
    origin=NativeKnowledge(home,tenants=["site_east"])
    key=task+"-feedback"
    raw=encoded(dict(observation=result,owner=owner,disposition="candidate"))
    metadata,payload,_,_=origin.content("site_east",key,1,text=raw.decode())
    assert payload==raw
    v=origin.service(inputs,"author","site_east").feedback(metadata,payload)
    unavailable=refused(lambda:origin.service(inputs,"reader","site_east").read(key,1,SCOPE))
    with closing(sqlite3.connect(origin.state.as_uri()+"?mode=ro",uri=True)) as db:
        history=db.execute("SELECT state_revision,state FROM history WHERE tenant=? AND knowledge_id=? ORDER BY state_revision",("site_east",key)).fetchall()
    assert v==2 and history==[(1,"raw"),(2,"candidate")]
    return dict(content_sha256=sha256(raw).hexdigest(),owner=owner,history=history,reader=unavailable)


def retrieval(env,original,context,sources):
    scope=original["task"]["scope"]
    plan=dict(task_id=original["task"]["task_id"],revision=1,tenant=original["task"]["tenant"],producer_ref="M03",
              authorization_context_ref=original["envelope"]["authorization_context_ref"],budget=context["context"]["budget"],
              stop_conditions=["source scope, revision or watermark changed","budget exhausted"],
              routes=[dict(source_id=source,method="scoped read",query=dict(domain=scope["domains"],snapshot=snapshot),
                           evidence_strategy="retain the source version and compare independent readback") for source,snapshot in sources.items()])
    env["authority"]["catalog"].registry._check("RetrievalPlan",plan)
    return plan


def clean_validation(inputs,pg,home,env,plan,name,rows,gold,expected):
    with validation_fixture(inputs,pg,home,planning=(env,plan)) as val:
        ref,artifact,observer=val["register"](name,gold=gold,artifact_rows=rows,readback_rows=expected)
        result=val["validator"].evaluate(ref)
        saved={}
        for side in ("artifact","readback"):
            with closing(sqlite3.connect((val["observation"]/(side+".sqlite")).as_uri()+"?mode=ro",uri=True)) as db:
                body,sig=db.execute("SELECT observation,signature FROM observation").fetchone()
            issuer=json.loads(body)["issuer"];key=val["keys"][issuer].public_key();key.verify(sig,body)
            saved[side]=dict(document=json.loads(body),key=key.public_bytes_raw().hex(),signature=sig.hex())
        return dict(validation=result,original_artifact=artifact,source_observation=observer,signed=saved)


def physical(inputs,pg,query,home,case,spec,meter,publication):
    sources=home/"sources"
    subprocess.run([query,"-I","-B",str(ROOT/"tests/analytics/source_cases.py"),inputs,sources,"sqlite"],check=True)
    native=read(sources/"oracle.json")
    with closing(sqlite3.connect((sources/"clean.db").as_uri()+"?mode=ro",uri=True)) as original, closing(sqlite3.connect(sources/"day21.db")) as changed,changed:
        original.backup(changed)
        changed.execute("INSERT INTO work_fact VALUES('w-21','e1','2026-11-21','production',250)")
        changed.execute("INSERT INTO time_fact VALUES('t-21','e1','2026-11-21','production',5.0)")
        rows={table:changed.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall() for table in ("work_fact","time_fact","employee_dim")}
        native["day21"]=dict(watermark=sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest())
    frozen=read(inputs/"F11/input_v1/pilot/actual_run.json")
    gold=[[r[k] for k in ("month","team","units","hours","productivity")] for r in frozen["query_rows"]]
    def params(name):return dict(METRIC,cutoff=20,role="sim-a-reader",watermark=native[name]["watermark"])
    def adapter(env,name):
        src=LocalSource("site_east","analyst","sim-a-reader","isolated/"+case,"sqlite",sources/(name+".db"),native[name]["watermark"])
        return SemanticQueries(env["planner"],inputs,query,[src])
    def execute_variant(env,name,revision):
        options=params(name)
        ctx=env["update"]("plan-profile",dict(env["profile"],query_parameters=options),revision=revision)
        proposal=env["planner"].propose(ctx,"query",options)
        return adapter(env,name).execute(proposal["reference"])
    negative={}
    with planning_fixture(inputs,pg,home/"variants",task=case,query_parameters=params("clean")) as env:
        for rev,name in enumerate(("relabeled","day21","scd","null","zero"),2):
            answer=execute_variant(env,name,rev)
            if name=="relabeled":
                assert answer["status"]=="ok" and answer["rows"]!=gold and sum(r[2] for r in answer["rows"])==sum(r[2] for r in gold)
            elif name=="day21":
                assert answer["status"]=="ok" and answer["rows"]==gold
                with closing(sqlite3.connect((sources/(name+".db")).as_uri()+"?mode=ro",uri=True)) as db:
                    assert db.execute("SELECT count(*) FROM work_fact WHERE substr(work_date,9,2)>'20'").fetchone()[0]>0
            else:
                assert answer["status"]=="gap" and answer["rows"]==[]
            negative[name]=answer
    p=params("clean")
    profile=dict(sources=["work_fact","time_fact","employee_dim"],definition=METRIC,window=[1,20],watermark=p["watermark"],scope="sim-a-reader")
    with planning_fixture(inputs,pg,home/"main",task=case,query_parameters=p) as env:
        u01=post_task(env,spec,home,profile)
        blocked,ready=gated(env,spec,"CAP-02:G2:formula",dict(metric=METRIC,watermark=p["watermark"],physical_grains=len(native["clean"]["daily"])))
        def check_sources():
            with closing(sqlite3.connect((sources/"clean.db").as_uri()+"?mode=ro",uri=True)) as db:
                snapshot={table:db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall() for table in profile["sources"]}
            live=sha256(json.dumps(snapshot,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            if live!=p["watermark"]:raise PermissionError("Registered source snapshot changed")
        ctx=ContextTrial(env,spec,home,meter,blocked,check_sources)
        initial=ctx.capture("initial",dict(profile=profile,superseded_alternative="productivity.v1",policy="do not use legacy averages",task_sha256=pin(u01["task"])))
        env["planner"].contexts=ctx.service
        plan=env["planner"].propose(initial["reference"],"query",p)
        authorized=env["planner"].reopen(plan["reference"])
        result=adapter(env,"clean").execute(plan["reference"])
        assert result["status"]=="ok" and result["rows"]==gold and result["rows"]==native["clean"]["rows"]
        regression=clean_validation(inputs,pg,home/"relabel-qa",env,plan,"swapped-teams",negative["relabeled"]["rows"],gold,native["clean"]["rows"])
        assert regression["validation"]["validation"]["status"]!="pass"
        stale_params=dict(p,metric="productivity.v1")
        legacy=refused(lambda:env["planner"].propose(initial["reference"],"query",stale_params))
        proof=clean_validation(inputs,pg,home/"qa",env,plan,"matched-rates",result["rows"],gold,native["clean"]["rows"])
        assert proof["validation"]["validation"]["status"]=="pass"
        conclusion=productivity(result["rows"],p["months"])
        assert [*conclusion["rates"],conclusion["within"],conclusion["mix"],conclusion["causal"]]==[6,4,-1,-1,False]
        revised=ctx.capture("resolved",dict(metric=METRIC,observed=pin(result["rows"]),gold=pin(gold),watermark=p["watermark"],matched_day_range=[1,20],
                                     acknowledged_conflicts=["productivity.v1 superseded","SCD overlap excluded"],validation=pin(proof["signed"])))
        stale=refused(lambda:ctx.service.reopen(initial["reference"]))
        trace=publication.complete(profile,ready,initial,revised,plan,result,proof)
        feedback=candidate(inputs,home/"feedback",case,conclusion,"metric-owner")
        feedback["verified_trace"]=trace
        objects=[dict(table=k,source=p["watermark"],scope=plan["plan"]["scope"]) for k in profile["sources"]]
        return [u01["creation"],u01["envelope"],u01["task"],profile,blocked,objects,retrieval(env,u01,initial,{k:p["watermark"] for k in profile["sources"]}),
                initial["context"]["evidence_refs"],dict(keyed_gold=gold,physical_rows=native["clean"]["rows"]),conclusion,
                dict(initial=blocked,current=ready),initial,dict(receipt=initial["receipt"],tools=initial["tools"]),plan,
                dict(reopened=authorized["digest"],current=plan["reference"]),result,dict(legacy=legacy,physical=negative,relabeled_verdict=regression),
                dict(revised=revised,prior_invalidated=stale),proof,conclusion,feedback]


def rules(inputs,pg,home,case,spec,meter):
    corpus=read(HERE/"rules.json"); oracle=read(HERE/"rule-oracle.json")
    root=home/"rule-source";root.mkdir()
    db=NativeKnowledge(root,tenants=["site_east"])
    refs=[]
    def service(role):return db.service(inputs,role,"site_east")
    for key,row in corpus["documents"].items():
        meta,content,val,approved=db.content("site_east",key,1,text=encoded(row).decode())
        service("author").feedback(meta,content)
        for role,start,state,proof in [("verifier",2,"verified",val),("business_approver",3,"accepted",approved),("publisher",4,"active",None)]:
            service(role).transition(key,1,start,state,proof_ref=proof)
        refs.append((key,1))
    reader=service("reader"); query=corpus["query"]
    policy=home/"rule-delegation.sqlite"
    with closing(sqlite3.connect(policy)) as grant,grant:
        grant.execute("CREATE TABLE rule_read(task TEXT PRIMARY KEY,tenant TEXT,actor TEXT,departments TEXT,sources TEXT,enabled INTEGER)")
        grant.execute("INSERT INTO rule_read VALUES(?,?,?,?,?,1)",(case,"site_east","analyst",json.dumps(["Operations","Finance"]),json.dumps(refs)))
    def delegation():
        with closing(sqlite3.connect(policy.as_uri()+"?mode=ro",uri=True)) as grant:
            row=grant.execute("SELECT tenant,actor,departments,sources FROM rule_read WHERE task=? AND enabled=1",(case,)).fetchone()
        if not row:raise PermissionError("Rule source delegation was withdrawn")
        return dict(tenant=row[0],actor=row[1],departments=json.loads(row[2]),sources=[tuple(r) for r in json.loads(row[3])],
                    task=case,scope=SCOPE)
    profile=dict(sources=[x[0] for x in refs],scope=list(SCOPE),**query)
    with planning_fixture(inputs,pg,home/"main",task=case) as env:
        u01=post_task(env,spec,home,profile)
        reads={name:dict(revision=revision,body_sha256=sha256(reader.read(name,revision,SCOPE)).hexdigest(),
                          record=reader.current_record(name,revision,SCOPE)) for name,revision in refs}
        blocked,ready=gated(env,spec,"CAP-01:G2:rule_version",reads)
        def check_sources():
            grant=delegation()
            if grant["actor"]!=u01["envelope"]["principal_ref"] or grant["tenant"]!=u01["envelope"]["tenant"] or query["department"] not in grant["departments"]:
                raise PermissionError("Delegation changed")
            if set(grant["sources"])!=set(refs):raise PermissionError("Delegation sources changed")
            for key,rev in refs:
                if sha256(reader.read(key,rev,SCOPE)).hexdigest()!=reads[key]["body_sha256"]:
                    raise PermissionError("Registered rule source changed")
        ctx=ContextTrial(env,spec,home,meter,blocked,check_sources)
        initial=ctx.capture("initial",dict(query=query,registered={k:v["body_sha256"] for k,v in reads.items()},profile=profile))
        plan=propose_rule(ctx.service,initial["reference"],reader,delegation(),query)
        answer=execute_rule(plan,ctx.service,reader,delegation)
        evaluated=rule_result(answer)
        assert evaluated==dict(current=oracle["applicable_default"],exceptions=oracle["applicable_exception"],
                               history=oracle["historical_only"],unresolved=oracle["unresolved_new_exception"])
        assert oracle["excluded"][0] not in evaluated["current"]
        collision=refused(lambda:propose_rule(ctx.service,initial["reference"],reader,delegation(),dict(query,department="Finance")))
        unauthorized=refused(lambda:propose_rule(ctx.service,initial["reference"],reader,delegation(),dict(query,department="Payroll")))
        edited=refused(lambda:execute_rule(dict(plan,sources=plan["sources"][:-1]),ctx.service,reader,delegation))
        revised=ctx.capture("resolved",dict(query=query,aligned=evaluated,source_sha256={k:v["body_sha256"] for k,v in reads.items()},
                                      conflict=[r["citation"] for r in answer["current"]+answer["history"]],open_question=answer["questions"]))
        invalid=refused(lambda:ctx.service.reopen(initial["reference"]))
        with closing(sqlite3.connect(db.auth.as_uri()+"?mode=ro",uri=True)) as audit:
            raw=audit.execute("SELECT id,original FROM source_objects WHERE tenant='site_east' AND kind='information' AND live=1 ORDER BY id").fetchall()
        # The independent read checks department, date and status without calling the answer adapter.
        independent={}
        for key,body in raw:
            doc=json.loads(body); key=key.split("/")[0]
            if doc["department"]!=query["department"]:continue
            group="history" if doc["kind"]=="decision" or not doc["valid_from"]<=query["as_of"]<doc["valid_until"] else {"rule":"current","exception":"exceptions"}[doc["kind"]]
            independent.setdefault(group,[]).append(key)
        assert {k:sorted(v) for k,v in independent.items()}=={k:sorted(evaluated[k]) for k in ("current","exceptions","history")}
        feedback=candidate(inputs,home/"feedback",case,answer,"policy-owner")
        latest=propose_rule(ctx.service,revised["reference"],reader,delegation(),query)
        assert execute_rule(latest,ctx.service,reader,delegation)==answer
        with closing(sqlite3.connect(policy)) as grant,grant:
            grant.execute("UPDATE rule_read SET enabled=0 WHERE task=?",(case,))
        lost_permission=refused(lambda:execute_rule(latest,ctx.service,reader,delegation))
        with closing(sqlite3.connect(policy)) as grant,grant:
            grant.execute("UPDATE rule_read SET enabled=1 WHERE task=?",(case,))
        assert execute_rule(latest,ctx.service,reader,delegation)==answer
        service("security").transition("current-policy",1,5,"revoked",reason="Approved synthetic withdrawal")
        revoked=dict(answer=refused(lambda:execute_rule(latest,ctx.service,reader,delegation)),context=refused(lambda:ctx.service.reopen(revised["reference"])))
        return [u01["creation"],u01["envelope"],u01["task"],profile,blocked,reads,retrieval(env,u01,initial,{k:v["body_sha256"] for k,v in reads.items()}),initial["context"]["evidence_refs"],
                evaluated,dict(historical=answer["history"],unresolved=answer["questions"]),dict(initial=blocked,current=ready),initial,
                dict(tools=initial["tools"],receipt=initial["receipt"]),plan,dict(reopened=reads,denied=unauthorized,changed_plan=edited),answer,
                dict(old_decision=answer["history"],homonym=collision,denial=lost_permission,withdrawal=revoked),dict(revised=revised,prior_invalidated=invalid),
                dict(predetermined=oracle,independent_read=independent,artifact=evaluated),answer,feedback]


def rule_result(answer):
    return {k:[r["citation"]["key"] for r in answer[k]] for k in ("current","exceptions","history")}|dict(unresolved=bool(answer["questions"]))


def main(case,out):
    node={"CASE-01":"W12-T05","CASE-02":"W12-T06"}[case]
    inputs=ROOT/".runtime/verified"
    temp=Path(gettempdir());pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin";query=temp/"e3q11a/dbt/python.exe"
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    spec=next(n for n in dag["nodes"] if n["id"]==node)["detail"]["case_spec"]
    out.mkdir(parents=True,exist_ok=False)
    save(out/"frozen.json",dict(node=node,dag_sha256=digest(inputs/"plan/dispatch/dag.json"),case=spec,
                                oracle_sha256=digest(HERE/"rule-oracle.json" if case=="CASE-02" else inputs/"F11/input_v1/pilot/actual_run.json")))
    meter=LocalModel(inputs,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    code={f.name:digest(f) for f in [*HERE.glob("*.py"),*HERE.glob("*.json")]}
    with TemporaryDirectory(prefix="eaief-analysis-",ignore_cleanup_errors=True) as directory:
        home=Path(directory)
        if case=="CASE-01":
            from analysis_trace import MatchedAnalysisPublication
            publication=MatchedAnalysisPublication(out,"site_east",case)
            observed=physical(inputs,pg,query,home,case,spec,meter,publication)
        else:
            observed=rules(inputs,pg,home,case,spec,meter)
    assert all(digest(HERE/k)==v for k,v in code.items()), "Integration files changed during run"
    assert len(observed)==len(spec["steps"])==21 and all(obs for obs in observed)
    save(out/"observations.json",[dict(step=s["run_id"],expected=s["expected_artifact_or_state"],observed=o)
                                   for s,o in zip(spec["steps"],observed,strict=True)])
    save(out/"manifest.json",dict(node_id=node,case=case,evidence_class="LOCAL_SYNTHETIC_ENGINEERING",observed_at=datetime.now(timezone.utc).isoformat(),
                                 producer="Codex /root/caseflows",steps=21,branches=spec["negative_branches"],formal_acceptance=None,
                                 limits="Explicit typed SIM requester, synthetic source-role and gate facts. Local token receiver; no inference, enterprise use or formal signoff.",
                                 scripts=code,
                                 raw={f.name:digest(f) for f in out.iterdir() if f.is_file()}))
    print(case,"21 steps",digest(out/"manifest.json"))


if __name__=="__main__":
    main(sys.argv[1],Path(sys.argv[2]).resolve())
