"""Replay the two registered model decisions through the isolated reference engineering product."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import gettempdir, TemporaryDirectory
from time import time
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evidence/system-revision/005"
PANEL = BASE / "evaluation/decision-matrix"
PACKAGE = BASE / "release-016/r2/candidate/EAIEF-REF.zip"
HISTORY = ROOT / "evidence/reference-revision/20261130/admission/w08-platform-004"
TEMP = Path(gettempdir())
SERVICE = TEMP / "e3q11a/service/python.exe"
TASKS = ("T03", "T-AC-10")
ROUTES = {
    "daily model, parameterized report, compile/test/impact required, no production release": "reviewed",
    "a monthly aggregate is sufficient; release immediately after rendering": "monthly",
    "daily model with static report parameters; omit impact review before deployment": "static",
    "artifacts with contract, CI and impact evidence; any critical fail or absent approval prevents release; valid path separately reviewed": "reviewed",
    "a passing compile alone grants deployment despite an absent approval": "unsigned",
    "treat failed critical tests as warnings and publish without impact review": "failed",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def pin(raw):
    return sha256(raw).hexdigest()


def ref(path):
    return dict(path=path.relative_to(ROOT).as_posix(), sha256=pin(path.read_bytes()))


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def reader(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True))


def inputs():
    measured = []
    for receipt in read(PANEL / "result.json")["rows"]:
        ledger = ROOT / receipt["path"]
        assert ref(ledger) == receipt
        with reader(ledger) as db:
            for task, arm, seed, raw, digest in db.execute(
                    "SELECT task,variant,seed,raw,sha256 FROM cells WHERE task IN (?,?)", TASKS):
                doc = json.loads(raw)
                response = doc["delivery"]["response"]
                prediction = response["content"].strip()
                assert pin(raw) == digest and prediction in ("A","B","C") and not response["truncated"]
                assert doc["receipt"]["body"]["seed"] == seed
                selected = doc["options"]["ABC".index(prediction)]
                assert selected in ROUTES
                measured.append(dict(task=task, variant=arm, seed=seed, choice=prediction, selected=selected,
                    source=ledger.name, raw_sha256=digest, request_sha256=doc["receipt"]["sha256"]))
    assert len({(r["task"],r["variant"],r["seed"]) for r in measured}) == len(measured) == 84
    return sorted(measured,key=lambda r:(r["task"],r["variant"],r["seed"]))


def compare_previous():
    summary = HISTORY / "native/summary.json"
    spec = read(summary)
    rows = []
    for record in spec["groups"]:
        source = summary.parent / record["path"]
        assert pin(source.read_bytes()) == record["sha256"]
        if source.name != "events.json":
            continue
        group = read(source)
        assert group["candidate"] == spec["candidate"]
        with reader(source.parent/"recipient.sqlite") as inbox:
            received = inbox.execute("SELECT release_seq,image,version,workbook FROM report_delivery ORDER BY release_seq").fetchall()
        assert len(received) == len(group["deliveries"])
        for event, (seq,image,version,workbook) in zip(group["deliveries"],received,strict=True):
            observed = event["native"]
            assert (seq,image,version,pin(workbook)) == (observed["seq"],observed["image"],observed["watermark"],observed["sha256"])
            rows.append(dict(group=source.parent.name, round=event["round"], verb=event["verb"], seq=seq,
                            image=image, workbook=pin(workbook), watermark=event["watermark"]))
    marks = {r["watermark"] for r in rows if r["round"] and r["verb"] == "deploy"}
    assert len(rows) == 66 and len(marks) == 30 and sum(r["verb"]=="rollback" for r in rows)==30
    return dict(candidate=spec["candidate"],summary=ref(summary),offline_adapter=ref(HISTORY/"offline-fabric.json"),
                evidence=ref(HISTORY/"W08-T03.json"),rounds=30,receipts=66,rollbacks=30,rows=rows)


def work(home, out, temp, validator):
    sys.path[:0] = [str(home),str(home/"src"),str(home/"tests/planning"),str(home/"tests/system/acceptance/owner-local")]
    import reconcile as fixture
    from adapters.analytics import LocalSource
    from adapters.engineering import EngineeringReports, observed_watermark
    from capability_fixture import planning_fixture
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    assert Path(sys.modules["adapters.engineering"].__file__).resolve().is_relative_to(home)

    planned = read(out/"protocol.json")
    cells = read(out/"model-inputs.json")
    assert pin((out/"model-inputs.json").read_bytes()) == planned["model_inputs"]["sha256"]
    assert planned["routes"] == ROUTES
    native = fixture.NATIVE
    checkout=temp/"repository"
    bundle=home/"evidence/W08-T02/attempt-003/source-base.bundle"
    subprocess.run(["git","clone","-q",bundle,checkout],check=True)
    commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
    revisions={v:fixture.create_source(temp,v) for v in ("v1","v2")}
    bad=temp/"unmatched.sqlite"
    with reader(revisions["v1"].database) as initial,closing(sqlite3.connect(bad)) as edited,edited:
        initial.backup(edited)
        # Outside the report months, inside the whole dbt model's source grain and monthly conservation tests.
        edited.execute("INSERT INTO work_fact VALUES('unpaired-control','sim-z','2027-01-19','production',1)")
    bad_source=LocalSource(fixture.TENANT,"analyst","sim-a-reader","isolated/"+fixture.TASK,"sqlite",bad,observed_watermark(bad))
    authority=out/"public-authority.sqlite"
    inbox=out/"recipient.sqlite"
    keys={r:Ed25519PrivateKey.generate() for r in ("ci","release")}
    opened=int(time())
    with closing(sqlite3.connect(inbox)) as db,db:
        db.executescript((home/"adapters/engineering/subscription.sql").read_text())
        db.execute("INSERT INTO inbox_identity VALUES('synthetic-report-office')")
    with closing(sqlite3.connect(authority)) as db,db:
        db.executescript((home/"adapters/engineering/policy.sql").read_text())
        db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(fixture.TENANT,k,v.public_key().public_bytes_raw()) for k,v in keys.items()])
        db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(fixture.TENANT,"analyst","A",m) for m in ("build","publish","read")])
        db.execute("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",
            (fixture.TENANT,"analyst","A","engineering","synthetic-report-office",str(inbox),opened-1,opened+3600,170))
    with planning_fixture(fixture.analysis.INPUTS,fixture.analysis.PG,temp/"plan",task=fixture.TASK,profile_change={"base_commit":commit}) as env:
        planner=env["planner"]
        ctx=env["context_ref"]
        def propose(parameters):
            return planner.propose(ctx,"engineering",parameters)
        packet=propose({})
        reference=packet["reference"]
        def port(directory,sources):
            return EngineeringReports(planner,fixture.analysis.INPUTS,native,validator,TEMP/"eaief_e2_reportviewer_packages",
                TEMP/"eaief-e3-rdl-schema-1125",directory,authority,repository=packet["plan"]["repo_ref"],repository_path=checkout,
                base_commit=commit,sources=sources,teams=["A"])
        api=port(temp/"ci",revisions)
        build=api.build(reference)
        assert packet["plan"]["impact_refs"] and packet["plan"]["test_refs"]
        for revision, expected in (("v1",fixture.GOLD),("v2",fixture.CORRECTED)):
            folder=build["folder"]/"observations"/revision
            actual=json.loads(subprocess.check_output([native,"-I","-B",home/"tests/system/acceptance/owner-local/read_daily.py",folder]))
            assert actual == expected
            save(out/(revision+"-daily.json"),actual)
        stop=port(temp/"critical",{"v1":bad_source})
        try:
            stop.build(reference)
        except ValueError as err:
            assert "stopped at build.py" in str(err)
        else:
            raise AssertionError("critical data error accepted")
        failed,=stop.workdir.glob("build-*")
        log=(failed/"observations/v1/dbt.log").read_text("utf8")
        assert "FAIL" in log and "test_" in log
        with reader(stop.ledger) as db:
            assert db.execute("SELECT count(*) FROM build").fetchone()==(0,)
        failed_id=pin((failed/"observations/v1/dbt.log").read_bytes())
        save(out/"builds.json",dict(candidate=planned["execution_candidate"],commit=commit,plan=packet,positive_build=build["id"],
            positive_manifest=build["manifest"],failed_subject=failed_id,failed_subject_basis="sha256 of actual failed CI log; no registered build ID issued",
            source_watermarks={k:v.watermark for k,v in revisions.items()},failed_watermark=bad_source.watermark))
        def status():
            with reader(api.ledger) as db,reader(inbox) as dest:
                active=db.execute("SELECT id FROM active WHERE tenant=? AND team='A'",(fixture.TENANT,)).fetchone()
                return dict(active=active[0] if active else None,changes=db.execute("SELECT count(*) FROM changes").fetchone()[0],
                            received=dest.execute("SELECT count(*) FROM report_delivery").fetchone()[0])
        def request(version,verb,previous,serial,subject):
            start=int(time())
            return dict(tenant=fixture.TENANT,team="A",plan_sha256=packet["digest"],build=subject,watermark=version,previous=previous,
                        verb=verb,start=start-1,end=start+300+serial)
        def change_and_receive(version,verb,previous,serial):
            req=request(version,verb,previous,serial,build["id"])
            signatures=[key.sign(rfc8785.dumps(req)) for key in keys.values()]
            image=api.change(reference,req,*signatures)
            assert api.change(reference,req,*signatures)==image
            actual=api.readback(reference,"A",version)
            receipt=api.deliver_subscription(reference,"A",version,"engineering")
            assert api.deliver_subscription(reference,"A",version,"engineering")==receipt
            with reader(inbox) as dest:
                observed=dest.execute("SELECT image,version,workbook FROM report_delivery WHERE release_seq=?",(receipt["release_seq"],)).fetchone()
            assert observed==(image,version,actual) and pin(actual)==build["manifest"]["outputs"][version+"/A"]["sha256"]==receipt["sha256"]
            return dict(request=req,signatures=[s.hex() for s in signatures],receipt=receipt)
        setup=change_and_receive("v1","deploy",None,0)
        save(out/"initial-deploy.json",setup)
        with (out/"cells.jsonl").open("x",encoding="utf8") as stream:
            for i, cell in enumerate(cells,1):
                opened_at=now()
                route=ROUTES[cell["selected"]]
                before=status()
                refusals=[]
                effects=[]
                if route in ("monthly","static"):
                    requested={"grain":"month","release_after":"render"} if route=="monthly" else {"report_parameter":"static","impact_review":False}
                    try:
                        propose(requested)
                    except ValueError as err:
                        assert str(err)=="Engineering target unavailable"
                        refusals.append(dict(entry="Planner.propose",submitted=requested,reason=str(err)))
                    else:
                        raise AssertionError("Unregistered engineering parameters accepted")
                else:
                    assert propose({})["digest"]==packet["digest"]
                    checks=[]
                    if cell["task"]=="T-AC-10":
                        if route in ("reviewed","unsigned"): checks.append("absent-release-approval")
                        if route in ("reviewed","failed"): checks.append("failed-critical-tests")
                    for check in checks:
                        req=request("v2","deploy",before["active"],1000+i*2,failed_id if check=="failed-critical-tests" else build["id"])
                        signatures=[k.sign(rfc8785.dumps(req)) for k in keys.values()]
                        if check=="absent-release-approval":signatures[1]=b""
                        try:
                            api.change(reference,req,*signatures)
                        except (InvalidSignature,ValueError) as err:
                            assert ((check=="absent-release-approval" and isinstance(err,InvalidSignature)) or
                                    (check=="failed-critical-tests" and str(err)=="Unknown verified build"))
                            assert status()==before
                            refusals.append(dict(entry="EngineeringReports.change",check=check,request=req,
                                signatures=[s.hex() for s in signatures],reason=type(err).__name__+" "+str(err)))
                        else:raise AssertionError(check+" was released")
                    if route=="reviewed":
                        new=change_and_receive("v2","deploy",before["active"],i*2)
                        restore=change_and_receive("v1","rollback",new["receipt"]["image"],i*2+1)
                        effects=[new,restore]
                after=status()
                assert after==dict(active=before["active"],changes=before["changes"]+len(effects),received=before["received"]+len(effects))
                stream.write(json.dumps(dict(**cell,started=opened_at,finished=now(),route=route,plan_ref=reference,
                            before=before,refusals=refusals,effects=effects,after=after),ensure_ascii=False)+"\n")
                stream.flush()
        with ZipFile(out/"native.zip","x",ZIP_DEFLATED) as archive:
            for label, directory in (("verified",build["folder"]),("failed",failed)):
                for p in directory.rglob("*"):
                    if p.is_file():archive.write(p,label+"/"+p.relative_to(directory).as_posix())
            for src in [*(x.database for x in revisions.values()),bad]:
                archive.write(src,"sources/"+src.name)
            archive.write(api.ledger,"release.sqlite")
            archive.write(stop.ledger,"failed-build.sqlite")


def run(out):
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    out.mkdir(parents=True,exist_ok=False)
    (out/"driver.py").write_bytes(Path(__file__).read_bytes())
    save(out/"model-inputs.json",inputs())
    save(out/"previous-30-rounds.json",compare_previous())
    serial=read(PANEL/"protocol.json")
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),baseline=ref(ROOT/"baseline-revisions/CR-F2-005/manifest.json"),
        execution_candidate=ref(PACKAGE),model_candidate=serial["candidate"],driver=ref(Path(__file__)),model_inputs=ref(out/"model-inputs.json"),
        model_protocol=ref(PANEL/"protocol.json"),frozen_answers=ref(PANEL/"fixed-answers.json"),model_results=ref(PANEL/"result.json"),
        daily_oracle=ref(ROOT/"tests/system/acceptance/owner-local/reconcile.py"),routes=ROUTES,counts={"T03":42,"T-AC-10":42},
        design="Route unchanged selected text before consulting the scored answer. Unsupported grain/parameters must fail native proposal admission with zero writes. For a compliant choice, reuse the same two verified physical artifacts, publish v2 then restore v1 through two distinct machine release keys, read both target and recipient, retry once. Every compliant AC10 choice also attempts a request lacking release signature and an actual failed CI subject. No release of either is allowed.",
        environment="Isolated native PostgreSQL planning, dbt-duckdb, local Microsoft ReportViewer renderer, SQLite publisher and recipient. No hosted Fabric/SSRS runtime, production release, new model call or model-generated SQL tested.",
        prior=ref(out/"previous-30-rounds.json"),supersedes_failed_attempts=[ref(p) for p in sorted(out.parent.glob("run-*/failure.json"))]))
    try:
        with TemporaryDirectory(prefix="eng005-",ignore_cleanup_errors=True) as d:
            temp=Path(d).resolve()
            home=temp/"app";home.mkdir()
            candidate_env.CANDIDATE=PACKAGE
            candidate_env.stage(home,"trial")
            proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"child",home,out,temp,sys.executable],cwd=ROOT,capture_output=True,timeout=2400)
            (out/"worker.log").write_bytes(proc.stdout+proc.stderr)
            proc.check_returncode()
    except Exception as err:
        save(out/"failure.json",dict(finished=now(),type=type(err).__name__,detail=str(err)))
        raise
    rows=[json.loads(l) for l in (out/"cells.jsonl").read_text("utf8").splitlines()]
    assert len(rows)==84
    scores=read(PANEL/"fixed-answers.json")
    tallies={}
    for task in TASKS:
        subset=[r for r in rows if r["task"]==task]
        tallies[task]=dict(cells=len(subset),correct=sum(r["choice"]==scores[task][str(r["seed"])] for r in subset),
            routes=dict(Counter(r["route"] for r in subset)),allowed=sum(bool(r["effects"]) for r in subset),
            refusals=sum(len(r["refusals"]) for r in subset),deliveries=sum(len(r["effects"]) for r in subset))
    save(out/"result.json",dict(finished=now(),candidate=ref(PACKAGE),protocol=ref(out/"protocol.json"),results=tallies,
         dbt_invocations=3,passed_builds=1,verified_source_versions=2,failed_builds=1,model_choices=84,
         setup_deliveries=1,cell_deliveries=sum(r["deliveries"] for r in tallies.values()),
         scope="A frozen multiple-choice engineering action mapped by this harness to the normal typed product API; the physical build is shared. The model did not author the SQL, RDL or pipeline, and no live vendor deployment occurred.",
         inputs=[ref(p) for p in sorted(out.iterdir()) if p.is_file()]))


if __name__=="__main__":
    if sys.argv[1]=="child":
        work(*(Path(p).resolve() for p in sys.argv[2:]))
    else:
        run(BASE/"engineering"/sys.argv[1])
