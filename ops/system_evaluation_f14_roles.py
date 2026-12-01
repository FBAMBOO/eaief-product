"""Observe distinct ordinary intake, discovery/probe, draft, execute and publication permissions."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_gate_findings as trial
from system_evaluation_cell_runner import attempt
f=trial.f
OUT=trial.OUT.parent/"roles-002"
DOC=f.ROOT/".runtime/verified/F11/05_engineering-design-specification.md"
def exercise(home):
    inputs=home/".runtime/verified";pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    sys.path[:0]=[str(home/"src"),str(home/"tests/execution"),str(home/"tests/knowledge"),str(inputs/"F11/f1/p04")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from broker_fixture import execution_fixture
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.gates.profiles import ProfileGate,encoded,sha
    import gate,run as fixture
    checks=[]
    def ck(id,obs,expected):checks.append(dict(test=id,observed=obs,expected=expected,passed=obs==expected))
    binding="SIM distinct operation review"
    with TemporaryDirectory(prefix="e3-permit-") as temp:
        local=Path(temp)
        with execution_fixture(inputs,pg,local/"broker") as env:
            plan=env["val"]["plan_env"];task=plan["task"];ctx=plan["contexts"];gate_db=plan["authority"]["gate_db"]
            asked=ctx.prepare(task,plan["question"],"full");read=ctx.reopen(asked)
            different=attempt(lambda:ctx.prepare(task,"Unregistered staffing request","full"))
            notes=dict(valid_ref=asked,actual_task=read["context"]["task_id"],mismatched_request=different)
            ck("intake opens source-scoped named request",notes["actual_task"],task)
            ck("different unregistered question",different["status"],"refused")
            planner=plan["planner"];draft=planner.propose(asked,"action",plan["params"]["action"]);reopened=planner.reopen(draft["reference"])
            ck("ordinary reusable action draft",reopened["digest"],draft["digest"])
            qname="SIM-hours-"+task[-9:]
            env["register"](qname);q=env["request"](qname);att=env["validated"](q);permit=env["approve"](q,att)
            def native(q):
                with env["witness"]() as w:
                    return [*w.execute("SELECT value,revision FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(q["tenant"],q["target"])).fetchone(),
                        w.execute("SELECT count(*) FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",(q["tenant"],q["intent"])).fetchone()[0]]
            before=native(q);ck("draft did not execute",before,[0,1,0])
            other="SIM-limited-role";env["register"](other);private=env["request"](other);vr=env["validated"](private)
            restricted=attempt(lambda:env["client"](actor="other-actor").submit(private,vr,env["approve"](private,vr)))
            no_effect=native(private);ck("draft does not authorize different executor",no_effect,[0,1,0])
            submitted=env["client"]().submit(q,att,permit);verified=env["client"]().readback(q["tenant"],q["intent"])
            ck("authorized operator submitted one controlled effect",[submitted,native(q)],["accepted",[7,2,1]])
            ops=dict(asked=notes,draft_reference=draft["reference"],draft_digest=draft["digest"],target_before=before,wrong_executor=restricted,denied_target=no_effect,
                validation=att,current_source_subject=q,submitted=submitted,verified=verified,current_target=native(q))
        key="SIM approved hours";root=local/"knowledge";root.mkdir()
        authority=NativeKnowledge(root)
        def svc(role):return authority.service(inputs,role,"tenant-A",clock=lambda:10)
        doc,raw,proof,approval=authority.content("tenant-A",key,1,text=binding)
        created=svc("author").feedback(doc,raw);verified=svc("verifier").transition(key,1,created,"verified",proof_ref=proof)
        wrong_stage=attempt(lambda:svc("publisher").transition(key,1,verified,"active"))
        accepted=svc("business_approver").transition(key,1,verified,"accepted",proof_ref=approval)
        wrong_role=attempt(lambda:svc("author").transition(key,1,accepted,"active"))
        ok=svc("publisher").transition(key,1,accepted,"active")
        ck("candidate cannot publish before independent acceptance",wrong_stage["status"],"refused")
        ck("writer cannot release previously accepted knowledge",wrong_role["status"],"refused")
        ck("published copy retrieved only after authorized role",[ok,svc("reader").read(key,1,SCOPE).decode()],[5,binding])
        ops["knowledge"]=dict(doc=doc,revisions=[created,verified,accepted,ok],no_acceptance=wrong_stage,wrong_role=wrong_role)
        auth=OUT/"phase-source.sqlite";reports=OUT/"phase-observations.sqlite"
        service=ProfileGate(inputs,auth,reports,token="SIM-phase-reader",clock=lambda:100)
        phases=[]
        with closing(sqlite3.connect(auth,isolation_level=None)) as src:
            src.executescript((home/"src/eaief/gates/profiles/authority.sql").read_text())
            for idx in range(8):
                stage="G"+str(idx);b=gate.Binding(task="phase."+stage,stage=stage);v=fixture.fixture(["CAP-02"],stage,dict.fromkeys(gate.DIMENSIONS,3),b)
                data={k:u for k,u in v.items() if k not in ("binding","registry")}|{"binding":asdict(b)}
                row=next(key for key,rule in gate.select(service.registry,["CAP-02"],stage).items() if rule["condition"]=={"op":"const","value":True})
                data["evidence"].pop(row);bounds=dict(calls=1,cost=1,tokens=1,bytes=1,duration=1)
                proposed=dict(source="catalog-A",tenant=b.tenant,scope=b.scope,permit="permit",op="discover",query="registered hours",fields=["metadata"],targets=[row],bounds=bounds,risk_reduction=1)
                data["probe"]=dict(candidates=[proposed],budget=bounds,max_rounds=2,no_progress=1,deadline=2)
                src.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(sha("SIM-phase-reader"),b.tenant,b.subject,b.task,b.stage))
                src.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?)",(b.tenant,b.subject,b.task,b.stage,encoded(data)))
                result=service.enrich(b.task,stage);phases.append(dict(stage=stage,result=result))
                ck("metadata discovery request at "+stage,len(result["reads"]),int(stage=="G1"))
        ops["phases"]=phases
    f.atomic(OUT/"observations.json",f.encoded(ops));f.atomic(OUT/"checks.json",f.encoded(checks))

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/"registration.json").exists():raise FileExistsError(OUT)
    labels=[s for s in DOC.read_text("utf8").splitlines() if any(s.startswith("| G"+str(i)+" ") for i in range(8))]
    assert len(labels)==8
    p=OUT/"registration.json";f.atomic(p,f.encoded(dict(registered=f.now(),candidate=f.ref(trial.CAND),node="W12-F14",prior=f.ref(trial.OUT/"end.json"),
        runner=f.ref(Path(__file__).resolve()),design=f.ref(DOC),stages=labels,criteria="Eight exact stages from deployed design; authentic registered question, harmless metadata lookup, action proposal with zero instrumented writes, ordinary actor and approval boundaries, independently verifiable application effect and independent knowledge release.")))
    with TemporaryDirectory(prefix="e3f14-dist-") as temp:
        home=Path(temp).resolve();f.candidate_env.CANDIDATE=trial.CAND;f.candidate_env.stage(home,"trial")
        start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
    f.atomic(OUT/"worker.log",proc.stdout+proc.stderr)
    if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-1000:])
    checks=f.read(OUT/"checks.json");f.atomic(OUT/"end.json",f.encoded(dict(start=start,end=f.now(),protocol=f.ref(p),checks=f.ref(OUT/"checks.json"),
        state=[f.ref(x) for x in sorted(OUT.glob("*.sqlite"))],observations=f.ref(OUT/"observations.json"),total=len(checks),passed=sum(c["passed"] for c in checks))))
if __name__=="__main__":
    if len(sys.argv)>1:exercise(Path(sys.argv[1]))
    else:run()
