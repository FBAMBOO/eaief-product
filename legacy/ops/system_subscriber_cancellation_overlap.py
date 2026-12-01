"""Run scheduled report delivery while an independent owner cancels ordinary subscriptions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns, time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_subscriber_audit_component import BASE, PACKAGE
from system_subscription_withdrawal_031 import backup, trial
from system_source_acceptance import now, read, ref, save

AREA=BASE/"cancellation-overlap"


def execute(home, validator, out):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/planning"),str(home/"tests/system/acceptance/owner-local")]
    import reconcile as fixture
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    spec=read(out/"protocol.json")
    assert Path(sys.modules["adapters.engineering"].__file__).resolve().is_relative_to(home)
    ids=spec["subscriptions"]
    with TemporaryDirectory(prefix="sub-cohort-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve()
        checkout=work/"checkout"
        subprocess.run(["git","clone","-q",home/"evidence/W08-T02/attempt-003/source-base.bundle",checkout],check=True)
        commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
        keys={role:Ed25519PrivateKey.generate() for role in ("ci","release")}
        owner=work/"authority.sqlite"
        inbox=out/"recipient.sqlite"
        with closing(sqlite3.connect(inbox)) as db,db:
            db.executescript((home/"adapters/engineering/subscription.sql").read_text())
            db.execute("INSERT INTO inbox_identity VALUES('batch')")
        start=int(time())
        def grant(key):
            return (fixture.TENANT,"analyst","A",key,"batch",str(inbox),start-1,start+1800,2)
        with closing(sqlite3.connect(owner)) as db,db:
            db.executescript((home/"adapters/engineering/policy.sql").read_text())
            db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(fixture.TENANT,r,k.public_key().public_bytes_raw()) for r,k in keys.items()])
            db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(fixture.TENANT,"analyst","A",op) for op in ("build","read","publish")])
            db.executemany("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",map(grant,["control",*ids]))
        sources={v:fixture.create_source(work,v) for v in ("v1","v2")}
        with planning_fixture(fixture.analysis.INPUTS,fixture.analysis.PG,work/"plan",task=fixture.TASK,profile_change={"base_commit":commit}) as env:
            plan=env["planner"].propose(env["context_ref"],"engineering",{})
            origin=plan["reference"]
            port=EngineeringReports(env["planner"],fixture.analysis.INPUTS,fixture.NATIVE,validator,
                trial.TMP/"eaief_e2_reportviewer_packages",trial.TMP/"eaief-e3-rdl-schema-1125",work/"publisher",owner,
                repository=plan["plan"]["repo_ref"],repository_path=checkout,base_commit=commit,sources=sources,teams=["A"])
            build=port.build(origin)
            def publish(v,prior):
                req=dict(tenant=fixture.TENANT,team="A",plan_sha256=plan["digest"],build=build["id"],watermark=v,
                         previous=prior,verb="deploy",start=start-1,end=start+1800)
                body=rfc8785.dumps(req)
                return port.change(origin,req,keys["ci"].sign(body),keys["release"].sign(body))

            with (out/"calls.jsonl").open("x",encoding="utf8") as calls,(out/"owner.jsonl").open("x",encoding="utf8") as owners:
                def deliver(v,key,phase,entered=None):
                    row=dict(subscription=key,watermark=v,phase=phase,started=now(),start_ns=perf_counter_ns())
                    if entered is not None:
                        def on_entry(frame,event,arg):
                            if event=="call" and frame.f_code is EngineeringReports.deliver_subscription.__code__:
                                row["native_entry_ns"]=perf_counter_ns()
                                entered.set()
                                sys.setprofile(None)
                        sys.setprofile(on_entry)
                    try:
                        row["result"]=port.deliver_subscription(origin,"A",v,key)
                    except PermissionError as exc:
                        row["result"]={"denied":str(exc)}
                    finally:
                        if entered is not None:
                            sys.setprofile(None)
                    row.update(finished=now(),finish_ns=perf_counter_ns())
                    calls.write(json.dumps(row)+"\n")
                    calls.flush()

                def mutate(batch,group,action,signal=None):
                    if signal is not None and not signal.wait(20):
                        raise RuntimeError("Normal scheduled delivery never entered the product")
                    row=dict(group=group,action=action,start_ns=perf_counter_ns(),started=now())
                    with closing(sqlite3.connect(owner)) as db,db:
                        if action=="cancel":
                            db.executemany("DELETE FROM report_subscription WHERE tenant=? AND actor=? AND team=? AND subscription=?",
                                [grant(k)[:4] for k in batch])
                        else:
                            db.executemany("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",map(grant,batch))
                        row["changed"]=db.total_changes
                        row["commit_requested"]=time()
                        db.commit()
                        row["acknowledged"]=time()
                        row["commit_ns"]=perf_counter_ns()
                    owners.write(json.dumps(row)+"\n")
                    owners.flush()

                v1=publish("v1",None)
                for k in ["control",*ids]:
                    deliver("v1",k,"initial")
                backup(inbox,out/"initial-inbox.sqlite")
                publish("v2",v1)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    for group in range(20):
                        batch=ids[5*group:5*group+5]
                        deliver("v2",batch[0],"pre")
                        entered=Event()
                        change=pool.submit(mutate,batch,group,"cancel",entered)
                        deliver("v2",batch[1],"overlap",entered)
                        change.result()
                        backup(owner,out/("owner-cancel-%02d.sqlite"%group))
                        for k in batch[2:]:
                            deliver("v2",k,"post")
                        for k in batch:
                            deliver("v2",k,"withdrawn-retry")
                        deliver("v2","control","control")
                        backup(inbox,out/("cancel-inbox-%02d.sqlite"%group))
                        mutate(batch,group,"restore")
                        for phase in ("restored","sent-retry"):
                            for k in batch:
                                deliver("v2",k,phase)
                backup(owner,out/"owner-final.sqlite")
                backup(port.ledger,out/"publisher.sqlite")


def run():
    prior=sorted(AREA.glob("attempt-*/end.json"))
    if prior and read(prior[-1])["code"]==0:
        print(ref(prior[-1]))
        return
    folder=AREA/("attempt-%03d"%(len(list(AREA.glob("attempt-*")))+1))
    folder.mkdir(parents=True)
    reg=folder/"protocol.json"
    save(reg,dict(driver=ref(Path(__file__).resolve()),registered_at=now(),candidate=ref(PACKAGE),
         prior=[ref(p) for p in prior],dataset="SYNTHETIC",node="CHECK-P02",criteria=["P02.2","P02.3","P02.4"],
         subscriptions=["scheduled-%03d"%i for i in range(100)],control="control",
         method="20 cohorts of 5. Deliver one v2 before cancellation. For one in flight, start the independent ordinary owner cancellation when the normal public API is entered. Deliver three after cancellation and retry all five while withdrawn. Leave a control grant active. Restore the five and replay twice. No changes to product scheduling or internal checks.",
         rule="At least one real source cancellation overlaps a pending normal call. No new effective delivery after source cancellation; an in-flight success requires source time before the cancellation commit. Denials must match native journal events and prior v1 receipts must persist. Regrant all and require physical exactly-once v2 receipts."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=PACKAGE
    started=now()
    with TemporaryDirectory(prefix="suboverlap-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,sys.executable,folder],
                         cwd=trial.TMP.resolve(),capture_output=True,timeout=1500)
        (folder/"process.log").write_bytes(p.stdout+p.stderr)
    save(folder/"end.json",dict(candidate=ref(PACKAGE),registration=ref(reg),started_at=started,ended_at=now(),code=p.returncode,
         raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f!=reg]))
    p.check_returncode()
    print(ref(folder/"end.json"))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        execute(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:
        run()
