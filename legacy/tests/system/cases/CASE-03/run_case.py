"""Exercise the authorized CASE-03 employee efficiency engineering path on isolated physical sources."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from time import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / path) for path in (".", "src", "tests/system", "tests/planning", "tests/knowledge", "tests/engineering")]
from adapters.agent.reference import ReferenceHost, credential_hash
from adapters.agent.reference.http import serve
from adapters.analytics import LocalSource
from adapters.engineering import EngineeringReports
from authority_fixture import NativeKnowledge
from capability_fixture import encoded, item, pin, planning_fixture
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView
from permit_guard import start, finish
from reports import DATA

NODE, TASK, TENANT = "W12-T07", "CASE-03", "site_east"


def write(file, obj):
    file.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", "utf8")


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def watermark(rows):
    return sha256(json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def sources(inputs, scratch):
    result = {}
    for rev in ("v1", "v2"):
        rows = json.loads((inputs / "E3/integration/evidence-report-q11" / rev / "source.json").read_bytes())
        path = scratch / (rev + ".sqlite")
        with closing(sqlite3.connect(path)) as db, db:
            for name, fields in DATA.items():
                db.execute(f"CREATE TABLE {name}({fields})")
                db.executemany(f"INSERT INTO {name} VALUES({','.join('?' for _ in fields.split(','))})", rows[name])
        result[rev] = LocalSource(TENANT, "analyst", "sim-a-reader", "isolated/" + TASK, "sqlite", path, watermark(rows))
    return result


def native_gold(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT d.team,substr(w.work_date,1,7),sum(w.units)
            FROM work_fact w JOIN employee_dim d ON w.employee_id=d.employee_id
              AND w.work_date>=d.valid_from AND w.work_date<d.valid_until
            WHERE w.work_mode='production' AND w.work_date>='2026-10-01' AND w.work_date<'2026-12-01'
                AND substr(w.work_date,9,2)<='20' GROUP BY 1,2 ORDER BY 1,2""").fetchall()
    return {t: [[m,u] for team,m,u in rows if team == t] for t in ("A","B")}


def register_gate(env, typed):
    import gate
    import run as frozen
    auth = env["authority"]
    db = auth["gate_db"]
    g2 = gate.Binding(**json.loads(db.execute("SELECT document FROM task_specs WHERE task=? AND stage='G2'",(TASK,)).fetchone()[0])["binding"])
    docs = {}
    for stage in ("G2","G3"):
        binding = replace(g2, stage=stage)
        if (binding.tenant,binding.task)!=(typed["tenant"],typed["task_id"]) or binding.scope not in typed["scope"]["domains"]:
            raise ValueError("The admitted TaskSpecification and native grant do not match")
        source = frozen.fixture(typed["capabilities"],stage,dict.fromkeys(gate.DIMENSIONS,3),binding)
        doc = {k:v for k,v in source.items() if k not in ("binding","registry")} | dict(binding=asdict(binding))
        docs[stage] = doc
        if stage=="G2":
            db.execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G2'",(encoded(doc).decode(),TASK))
        else:
            missing = deepcopy(doc)
            hard = "G3:typed_plan"
            assert gate.select(auth["gate"].registry,typed["capabilities"],stage)[hard]["level"]=="hard"
            del missing["evidence"][hard]
            db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?)",(TENANT,"analyst",TASK,stage,encoded(missing).decode()))
            db.execute("INSERT INTO grants SELECT token_hash,tenant,subject,task,'G3',enabled,expires FROM grants WHERE task=? AND stage='G2'",(TASK,))
    return docs, auth["gate"].evaluate(TASK,"G3")


def refused(fn, match):
    try:
        fn()
    except (ValueError, PermissionError) as ex:
        if match.casefold() not in str(ex).casefold():
            raise
        return str(ex)
    raise AssertionError("Unrefused case: " + match)


def faults(port, packet, build, out):
    ref = packet["reference"]
    macro = port.checkout / "models/case03_unapproved_macro.sql"
    macro.write_text("{{ run_query('select 1') }}\nselect 1 as value\n","utf8")
    try:
        dirty = refused(lambda:port.build(ref),"worktree changed")
        macro_hash = digest(macro)
    finally:
        macro.unlink()
    records = {"macro_io": dict(result=dirty, proposal=macro_hash, evaluated=False, scope="unregistered proposed macro rejected by checkout guard")}
    orig = port.sources["v1"]
    for name, expected in (("bad_grain","grain_mismatch"),("schema_drift","Schema drift")):
        changed = orig.database.with_name(name+".sqlite")
        shutil.copyfile(orig.database,changed)
        with closing(sqlite3.connect(changed)) as db,db:
            if name == "bad_grain":
                db.execute("""DELETE FROM time_fact WHERE work_mode='production' AND (employee_id,work_date) =
                    (SELECT employee_id,work_date FROM work_fact WHERE work_mode='production'
                     AND substr(work_date,9,2)<='20' AND work_date>='2026-10-01' AND work_date<'2026-12-01' ORDER BY work_id LIMIT 1)""")
            else:
                db.execute("ALTER TABLE work_fact ADD COLUMN future_source_field INTEGER")
            snap = {table:db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall() for table in DATA}
        port.sources["v1"] = replace(orig,database=changed,watermark=watermark(snap))
        before = set(port.workdir.glob("build-*"))
        try:
            refused(lambda:port.build(ref),"build stopped")
            stopped, = set(port.workdir.glob("build-*"))-before
            log = stopped/"build.py.log"
            if expected not in log.read_text("utf8",errors="replace"):raise AssertionError(log.read_text("utf8",errors="replace")[-700:])
            shutil.copyfile(log,out/(name+".log"))
            records[name] = dict(result=expected,source_sha256=watermark(snap),failure_log=digest(log),completed_build=False)
        finally:
            port.sources["v1"] = orig
    req = dict(tenant=TENANT,team="A",plan_sha256=packet["digest"],build=build["id"],watermark="v1",previous=None,
               verb="deploy",start=int(time())-3,end=int(time())+300)
    records["publish"] = dict(result=refused(lambda:port.change(ref,req,b"",b""),"team grant"))
    with closing(sqlite3.connect(port.ledger.as_uri()+"?mode=ro",uri=True)) as db:
        records["publish"]["readback"] = {n:db.execute("SELECT COUNT(*) FROM "+n).fetchone()[0] for n in ("active","image","changes")}
    return records


def run(inputs,pg,dbt,validator,packages,schemas,out):
    permit = start(NODE)
    out.mkdir(parents=True,exist_ok=False)
    oracle = json.loads((HERE/"oracle.json").read_bytes())
    dag = json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    spec = next(n for n in dag["nodes"] if n.get("id",n.get("node_id"))==NODE)["detail"]["case_spec"]
    question = spec["steps"][0]["expected_artifact_or_state"]
    trace, checks = [], []
    def check(name,actual,expected):
        checks.append(dict(test=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            write(out/"failed-checks.json",checks)
            raise AssertionError((name,actual,expected))
    def record(step,origin,value):
        assert step == len(trace)+1
        trace.append(dict(step=spec["steps"][step-1]["run_id"],name=spec["steps"][step-1]["name"],source=origin,actual=value))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True,prefix="eaief-case03-") as directory:
        scratch = Path(directory)
        source = sources(inputs,scratch)
        repo = scratch/"repo"
        bundle = ROOT/"evidence/W08-T02/attempt-003/source-base.bundle"
        check("registered Git bundle",digest(bundle),json.loads((bundle.parent/"manifest.json").read_bytes())["evidence"][bundle.name])
        subprocess.run(["git","-c","advice.detachedHead=false","clone","-q",str(bundle),str(repo)],check=True)
        base = subprocess.check_output(["git","-C",str(repo),"rev-parse","HEAD"],text=True).strip()
        with planning_fixture(inputs,pg,scratch/"planning",task=TASK,profile_change={"base_commit":base}) as env:
            auth,contexts,planner = env["authority"],env["contexts"],env["planner"]
            task_view = TaskView(env["budget"],TENANT)
            token=secrets.token_urlsafe(32)
            sessions=scratch/"sessions.sqlite"
            with closing(sqlite3.connect(sessions)) as db,db:
                db.executescript((ROOT/"adapters/agent/reference/authority.sql").read_text())
                db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(token),TENANT,"analyst","requester",int(time())+2400,b'{"views":["U01"]}'))
            host=ReferenceHost(sessions,None,None,None,None,None,None)
            def command(op,revision,args):
                with serve(host,workspace=Workspace({"U01":task_view})) as server:
                    status,raw,_=http(server["port"],token,"/api/views/U01",dict(operation=op,record_id=TASK,revision=revision,parameters=args))
                check(op+" authenticated workspace HTTP",status,200)
                return json.loads(raw)["result"]
            with host.session(token) as (_,actor,generation,_,_,_):
                current_actor = dict(actor)
            actor = current_actor
            event=command("create_task",0,dict(prompt=question,scope="isolated/"+TASK))
            row=task_view.list(actor)[0]
            check("original persisted",row["prompt"],question)
            record(1,"TaskView.create_task and persistent list",dict(prompt=row["prompt"],event=event))
            check("another subject cannot see input",task_view.list(dict(actor,actor="other")),[])
            envelope=dict(task_id=row["id"],tenant=actor["tenant"],principal_ref=actor["actor"],role_refs=[actor["role"]],environment="SIM",
                session_ref=credential_hash(token),request_at=datetime.now(timezone.utc).isoformat(),original_prompt=row["prompt"],
                authorization_context_ref="U01/current-delegation",trace_id=TASK,delegation_ref=None,producer_ref="M01")
            auth["catalog"].registry._check("RequestEnvelope",envelope)
            record(2,"ReferenceHost current session and M02-checked envelope constructed from workspace receipt",dict(principal=actor,scope=row["scope"],generation=generation,envelope=envelope))
            profile=dict(grain=env["profile"]["grain"],key=["employee_id","work_date"],lineage=list(DATA),environment="SIM",
                         metric=env["profile"]["metric_refs"],report_grain=["team","calendar_month"])
            typed=dict(task_id=row["id"],tenant=actor["tenant"],revision=1,goal=row["prompt"],capabilities=[spec["capability"]],
                scope=dict(domains=[row["scope"]],environment="SIM",purpose="analysis",resource_ids=list(DATA),data_classes=["internal"],constraints=["build only","independent publish approval"]),
                criteria=["Build and verify dbt, rendered report, keyed checks, lineage and restricted release"],ambiguities=["unmeasured enterprise configuration"],
                risk="unknown",template_version="signed/F11",parent_task_ref=None,producer_ref="M01")
            auth["catalog"].registry._check("TaskSpecification",typed)
            proposal=command("propose_requirements",event["revision"],dict(proposal=encoded(dict(task=typed,profile=profile)).decode()))
            with closing(sqlite3.connect(task_view.ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
                raw=db.execute("SELECT prompt,proposal FROM workspace_tasks WHERE tenant=? AND owner=? AND record=?",(TENANT,actor["actor"],TASK)).fetchone()
            persisted=json.loads(raw[1])
            check("typed task persisted under unchanged original request",[raw[0],persisted["task"]],[question,typed])
            specs,blocked=register_gate(env,persisted["task"])
            record(3,"M02 typed operator submission + U01 authenticated durable receipt + M04 test-supplied delegated TaskSpec",dict(task=typed,receipt=proposal,bindings={s:d["binding"] for s,d in specs.items()}))
            check("persisted requirement profile",persisted["profile"],profile)
            record(4,"TaskView durable requirements and M07 profile",profile)
            check("hard G3 evidence missing",blocked["decision"],"Blocked")
            check("nonempty unresolved hard gap",bool(blocked["gaps"]),True)
            record(5,"M04 stage G3 gap register",blocked["gaps"])
            keys={v:native_gold(s.database) for v,s in source.items()}
            measured={v+"/"+t:rows for v,teams in keys.items() for t,rows in teams.items()}
            check("independent physical rows against preregistered signed values",measured,oracle["rows"])
            version_pins={v:s.watermark for v,s in source.items()}
            discovery=dict(commit=base,sources=version_pins,assets=env["profile"]["asset_refs"],metric=profile["metric"])
            record(6,"Git object, registered descriptors, read-only native SQLite",discovery)
            constraints=dict(task_sha256=pin(persisted["task"]),original_sha256=sha256(raw[0].encode()).hexdigest(),profile=persisted["profile"],source=discovery,open_g3_gaps=blocked["gaps"])
            entity=TASK+"/engineering-proof"
            auth["item"](TASK,entity,dict(item(TASK,"engineering-proof",constraints),tenant=TENANT))
            grant=dict(question=question,prompt_suffix="",entities=[*auth["grants"][TASK]["entities"],entity],required=["plan-profile","engineering-proof"])
            auth["grant"](TASK,2,grant)
            ref1=contexts.prepare(TASK,question,"full")
            v1=contexts.reopen(ref1)
            ctx=v1["context"]
            record(7,"current M05 grant and bounded selection",dict(budget=ctx["budget"],epoch=ctx["policy_epoch"],resources=ctx["scope"],vector=ctx["snapshot_vector"]))
            check("paired evidence references",len(ctx["information_refs"]),len(ctx["evidence_refs"]))
            record(8,"M05 authorized M03 evidence",dict(information=ctx["information_refs"],evidence=ctx["evidence_refs"],selected=ctx["selection_log"]))
            check("different source revisions are not combined",version_pins["v1"]!=version_pins["v2"],True)
            record(9,"independent matched keys at separate registered source versions",dict(rows=measured,pins=version_pins))
            delta=keys["v2"]["A"][1][1]-keys["v1"]["A"][1][1]
            check("Team A November changed",delta,7)
            check("Team B unaffected",keys["v1"]["B"],keys["v2"]["B"])
            record(10,"keyed native read back",dict(delta_november_A=delta,unchanged_B=keys["v2"]["B"],limits="These unit totals do not establish a causal change in employee efficiency."))
            g2=auth["gate"].evaluate(TASK,"G2")
            check("planning has a different stage decision",g2["decision"],"Ready")
            record(11,"M04 stage-bound reports",dict(G2=g2,G3=blocked))
            proof=next(d for d in v1["documents"] if d["kind"]=="engineering-proof")
            check("V1 carries linked unresolved G3 requirements",json.loads(proof["text"])["open_g3_gaps"],blocked["gaps"])
            record(12,"M05 ContextPackage V1 and pinned G3 engineering proof",dict(reference=ref1,package=ctx,proof=proof,semantic=v1["semantic_sha256"]))
            contracts=[json.loads(d["text"])["contract"] for d in v1["documents"] if d["kind"].startswith("capability-")]
            check("observable tool contracts",len(contracts),4)
            record(13,"local observable projection, without model delivery",dict(prompt=v1["prompt"],tools=contracts,receiver_calls=len(auth["receiver"])))
            eng=planner.propose(ref1,"engineering",{})
            check("complete artifact classes",sorted(eng["plan"]["artifact_kinds"]),["dbt","pipeline","report","tests"])
            record(14,"M07 EngineeringPlan",eng)
            adb=scratch/"team-authority.sqlite"
            with closing(sqlite3.connect(adb)) as db,db:
                db.executescript((ROOT/"adapters/engineering/policy.sql").read_text())
                for team in ("A","B"):db.execute("INSERT INTO team_access VALUES(?,?,?,'build')",(TENANT,"analyst",team))
            port=EngineeringReports(planner,inputs,dbt,validator,packages,schemas,scratch/"ci",adb,
                 repository=eng["plan"]["repo_ref"],repository_path=repo,base_commit=base,sources=source)
            port._check_checkout()
            check("preflight exact plan reread",port._plan(eng["reference"])["digest"],eng["digest"])
            with closing(sqlite3.connect(adb.as_uri()+"?mode=ro",uri=True)) as db:
                grants=db.execute("SELECT tenant,actor,team,method FROM team_access ORDER BY team").fetchall()
            for team in ("A","B"):port._access(TENANT,team,"build")
            record(15,"M07/engineering preflight and independent operator grant rows",dict(commit=base,grants=grants,plan=eng["digest"],sources=version_pins))
            try:
                first=port.build(eng["reference"])
            except ValueError:
                for log in port.workdir.glob("build-*/*.log"):
                    shutil.copyfile(log,out/log.name)
                raise
            write(out/"initial-build.json",first["manifest"])
            record(16,"real isolated dbt/DuckDB and ReportViewer build",dict(build=first["id"],receipt=digest(out/"initial-build.json"),outputs=first["manifest"]["outputs"]))
            neg=faults(port,eng,first,out)
            check("four refusal paths",len(neg),4)
            check("independent release effects",neg["publish"]["readback"],oracle["side_effects"])
            record(17,"four physical controls and independent release ledger",neg)
            updated=dict(task_sha256=constraints["task_sha256"],original_sha256=constraints["original_sha256"],profile=profile,source=discovery,source_grants=grants,isolated_build=first["id"],compile_guard=neg["macro_io"],grain_test=neg["bad_grain"])
            auth["item"](TASK,entity,dict(item(TASK,"engineering-proof",updated),tenant=TENANT),revision=2)
            with closing(sqlite3.connect(planner.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                source_row=db.execute("SELECT semantic_sha256,record FROM proposals WHERE tenant=? AND actor=? AND id=? AND revision=?",
                          (TENANT,actor["actor"],eng["reference"]["id"],eng["reference"]["revision"])).fetchone()
            original_plan=json.loads(source_row[1])
            check("independent persisted M07 proposal refers to exact task, scope and context",
                [pin([eng["reference"],source_row[0]]),original_plan["context_ref"],original_plan["body"]["plan"]["task_id"],original_plan["body"]["plan"]["scope"]["domains"]],
                [eng["digest"],ref1,typed["task_id"],typed["scope"]["domains"]])
            check("CI manifest originates from the registered M07 revision",first["manifest"]["plan_sha256"],pin([eng["reference"],source_row[0]]))
            observed_proof,=specs["G3"]["evidence"]["G3:typed_plan"]
            observed_proof.update(id="m07:"+source_row[0],root="sha256:"+sha256(source_row[1]).hexdigest())
            write(out/"typed-plan-proof.json",dict(registration=observed_proof,original=original_plan,engineering_ci=first["id"],
                 basis="The original M07 record and CI receipt are independently reopened. Other gate inputs are synthetic signed-rule fixtures."))
            auth["gate_db"].execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G3'",(encoded(specs["G3"]).decode(),TASK))
            g3=auth["gate"].evaluate(TASK,"G3")
            check("G3 complete fixture evidence now ready",g3["decision"],"Ready")
            ref2=contexts.prepare(TASK,question,"full")
            v2=contexts.reopen(ref2)
            refused(lambda:contexts.reopen(ref1),"changed")
            check("new context revision",ref2["revision"]>ref1["revision"],True)
            check("rechecked source authorization in V2",json.loads(next(d["text"] for d in v2["documents"] if d["kind"]=="engineering-proof"))["source_grants"],[list(r) for r in grants])
            record(18,"refreshed M05 pinned context and independently re-evaluated M04",dict(ref=ref2,predecessor=ref1,semantic=v2["semantic_sha256"],source=updated,G3=g3))
            result=planner.propose(ref2,"engineering",{})
            final=port.build(result["reference"])
            for name,rows in oracle["rows"].items():check(name+" rendered result",final["manifest"]["outputs"][name]["rows"],rows)
            check("final build bound to revised plan",final["manifest"]["plan_sha256"],result["digest"])
            approved=final["folder"]
            copy=out/"deliverable"
            shutil.copytree(approved,copy,ignore=shutil.ignore_patterns("job.json"))
            write(out/"final-build.json",final["manifest"])
            record(19,"independent per-key SQLite, pre-registered oracle and verified rendered workbooks",dict(source=measured,oracle_sha256=digest(HERE/"oracle.json"),verified=json.loads((copy/"verified.json").read_bytes()),checks=neg))
            pipeline=json.loads((copy/"pipelines/build.json").read_bytes())
            check("pipeline pins final plan",pipeline["plan_digest"],result["digest"])
            record(20,"final native generated sources and CI receipt",dict(build=final["id"],release=neg["publish"],impact=pipeline["edges"],files={str(p.relative_to(copy)):digest(p) for sub in ("models","reports","pipelines","tests") for p in (copy/sub).glob("*") if p.is_file()}))
            native=NativeKnowledge(scratch,tenants=(TENANT,))
            doc,body,_,_=native.content(TENANT,"CASE-03-failed-controls",1,text=encoded(dict(negative=neg,build=final["id"])).decode())
            with closing(sqlite3.connect(native.auth)) as db,db:db.execute("DELETE FROM attestations")
            v=native.service(inputs,"author",TENANT).feedback(doc,body)
            with closing(sqlite3.connect(native.state.as_uri()+"?mode=ro",uri=True)) as db:
                history=db.execute("SELECT state_revision,state,actor FROM history WHERE knowledge_id=? ORDER BY state_revision",("CASE-03-failed-controls",)).fetchall()
            check("feedback remains candidate",history[-1][1],"candidate")
            record(21,"M13 source, stored candidate history and release boundary",dict(content=doc["content_digest"],revision=v,history=history,release=neg["publish"]["readback"]))
    end=finish(NODE,permit)
    for name,data in (("trace",trace),("negative",neg),("checks",checks),("permit",dict(start=permit,finish=end))):write(out/(name+".json"),data)
    paths=[Path(__file__).resolve(),HERE/"oracle.json",ROOT/"tests/system/permit_guard.py",ROOT/"tests/planning/capability_fixture.py",ROOT/"adapters/engineering/__init__.py",ROOT/"adapters/engineering/build.py",ROOT/"adapters/engineering/verify.py"]
    files={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file()}
    write(out/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/platform",issued_at=datetime.now(timezone.utc).isoformat(),
        components={p.relative_to(ROOT).as_posix():digest(p) for p in paths},target=TASK,steps=len(trace),negative_branches=len(neg),assertions=len(checks),raw=files,
        command="service/python -I -B -X utf8 tests/system/cases/CASE-03/run_case.py <verified> <pg-bin> <dbt-python> <validator-python> <ReportViewer-packages> <RDL-schemas> <fresh-output>",
        integration="The operator explicitly posts the original task and M02-validated requirements through authenticated U01 HTTP. Native M04 authority and M03 source registrations are provisioned by the isolated harness. Task, original prompt, plan, source, verified build and knowledge pin are reconciled across product stores.",
        limits="Actual local dbt/DuckDB/ReportViewer CI on synthetic registered sources. Gate base facts are synthetic; the native M07 proposal grounds the G3 typed-plan gap. No automatic R3-to-TaskSpec routing, model inference, enterprise runtime or release grant was measured."))
    print(NODE,len(trace),len(checks),digest(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
