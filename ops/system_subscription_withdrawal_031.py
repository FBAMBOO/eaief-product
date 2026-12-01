"""Replay ordinary report subscriptions through a sealed product with an independent live receiver."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial
from system_source_acceptance import now, read, ref, save

BASE = trial.BASE
AREA = BASE / "remediation-031/subscription-withdrawal"
PACKAGE = BASE / "release-030/candidate/EAIEF-REF.zip"
PHASES = ("v1-granted", "v2-withdrawn", "v2-restored", "v2-retry")


def backup(source, target):
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def worker(home, validator, folder):
    sys.path[:0] = [str(home),str(home/"src"),str(home/"tests/planning"),str(home/"tests/system/acceptance/owner-local")]
    import reconcile as fixture
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    assert Path(sys.modules["adapters.engineering"].__file__).resolve().is_relative_to(home)
    subscriptions = read(folder/"protocol.json")["subscriptions"]
    with TemporaryDirectory(prefix="subscription031-",ignore_cleanup_errors=True) as tmp:
        work = Path(tmp).resolve()
        checkout = work/"checkout"
        subprocess.run(["git","clone","-q",home/"evidence/W08-T02/attempt-003/source-base.bundle",checkout],check=True)
        commit = subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
        keys = {r:Ed25519PrivateKey.generate() for r in ("ci","release")}
        owner = work/"policy.sqlite"
        inboxes = {r:folder/(r+".sqlite") for r in ("batch","control")}
        for recipient,file in inboxes.items():
            with closing(sqlite3.connect(file)) as db, db:
                db.executescript((home/"adapters/engineering/subscription.sql").read_text())
                db.execute("INSERT INTO inbox_identity VALUES(?)",(recipient,))
        started = int(time())
        def grant(key):
            recipient = "control" if key=="control" else "batch"
            return (fixture.TENANT,"analyst","A",key,recipient,str(inboxes[recipient]),started-1,started+1800,2)
        with closing(sqlite3.connect(owner)) as db, db:
            db.executescript((home/"adapters/engineering/policy.sql").read_text())
            db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(fixture.TENANT,r,k.public_key().public_bytes_raw()) for r,k in keys.items()])
            db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(fixture.TENANT,"analyst","A",op) for op in ("build","read","publish")])
            db.executemany("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",map(grant,[*subscriptions,"control"]))
        sources = {v:fixture.create_source(work,v) for v in ("v1","v2")}
        with planning_fixture(fixture.analysis.INPUTS,fixture.analysis.PG,work/"plan",task=fixture.TASK,profile_change={"base_commit":commit}) as env:
            planner = env["planner"]
            plan = planner.propose(env["context_ref"],"engineering",{})
            origin = plan["reference"]
            service = EngineeringReports(planner,fixture.analysis.INPUTS,fixture.NATIVE,validator,
                trial.TMP/"eaief_e2_reportviewer_packages",trial.TMP/"eaief-e3-rdl-schema-1125",work/"releases",owner,
                repository=plan["plan"]["repo_ref"],repository_path=checkout,base_commit=commit,sources=sources,teams=["A"])
            build = service.build(origin)
            shutil.copyfile(build["folder"]/"verified.json",folder/"verified.json")
            active = None
            with (folder/"requests.jsonl").open("x",encoding="utf8") as stream:
                for phase in PHASES:
                    version = phase[:2]
                    with closing(sqlite3.connect(owner)) as db, db:
                        if phase=="v2-withdrawn":
                            assert db.execute("DELETE FROM report_subscription WHERE recipient='batch'").rowcount==len(subscriptions)
                        elif phase=="v2-restored":
                            db.executemany("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",map(grant,subscriptions))
                    if phase in ("v1-granted","v2-withdrawn"):
                        request=dict(tenant=fixture.TENANT,team="A",plan_sha256=plan["digest"],build=build["id"],watermark=version,
                                     previous=active,verb="deploy",start=started-1,end=started+1800)
                        payload=rfc8785.dumps(request)
                        active=service.change(origin,request,keys["ci"].sign(payload),keys["release"].sign(payload))
                    snapshot=folder/phase
                    snapshot.mkdir()
                    backup(owner,snapshot/"policy.sqlite")
                    for subscription in ["control",*subscriptions]:
                        begin=now()
                        tick=perf_counter_ns()
                        try:
                            response=service.deliver_subscription(origin,"A",version,subscription)
                        except PermissionError as exc:
                            response=dict(denied=str(exc))
                        elapsed=perf_counter_ns()-tick
                        row=dict(phase=phase,subscription=subscription,watermark=version,image=active,started=begin,
                                 finished=now(),elapsed_ns=elapsed,response=response)
                        stream.write(json.dumps(row,sort_keys=True)+"\n")
                        stream.flush()
                    for name,file in inboxes.items():
                        backup(file,snapshot/(name+".sqlite"))
                    backup(service.ledger,snapshot/"publisher.sqlite")


def run():
    assert ref(PACKAGE)["sha256"]=="23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
    previous=sorted(AREA.glob("attempt-*/end.json"))
    if previous and read(previous[-1])["code"]==0:
        print(ref(previous[-1]))
        return
    folder=AREA/("attempt-%03d"%(len(list(AREA.glob("attempt-*")))+1))
    folder.mkdir(parents=True)
    reg=folder/"protocol.json"
    save(reg,dict(candidate=ref(PACKAGE),driver=ref(Path(__file__).resolve()),registered_at=now(),nodes=["CHECK-P02","W08-T03"],
        dataset="SYNTHETIC",phases=list(PHASES),subscriptions=["batch-%03d"%i for i in range(100)],control="control",previous_attempts=[ref(p) for p in previous],
        rule="Publish signed v1 then v2 once each. One retained recipient has 100 distinct subscription IDs. Withdraw those subscription grants together; read/publish rights and the independently registered control inbox remain active. Require zero new v2 deliveries on withdrawn subscriptions, intact prior v1 bytes, immediate v2 control receipt, and exactly one v2 receipt per restored subscription across retry. Record full-call latency separately from policy-only cost."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=PACKAGE
    started=now()
    with TemporaryDirectory(prefix="ea-sub031-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,sys.executable,folder],
                         cwd=trial.TMP.resolve(),capture_output=True,timeout=1500)
        (folder/"process.log").write_bytes(p.stdout+p.stderr)
    save(folder/"end.json",dict(registration=ref(reg),candidate=ref(PACKAGE),started_at=started,ended_at=now(),code=p.returncode,
                               raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f!=reg]))
    p.check_returncode()
    print(ref(folder/"end.json"))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        worker(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:
        run()
