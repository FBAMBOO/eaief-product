"""Run the committed 036/7B holdout through the installed product after its development screen."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_retrieval_blind_032 import engine,DRIVER
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/order-capability"
PANEL=AREA/"transfer/blind"
RUN=PANEL.parent/"blind-native-036"
SELF=Path(__file__).resolve()


def worker(home,lane):
    from system_capability_gate_037 import bind_host
    reg=read(RUN/"registration.json")
    assert reg["runner"]==ref(SELF)
    bind_host(home)
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and "independent-oracles" in Path(args[0]).parts:
            raise PermissionError("Worker receives only the public staged material")
    sys.addaudithook(guard)
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    scope={**vars(engine),"RUN":RUN,"PANEL":PANEL}
    file=checked(reg["worker"]);exec(compile(file.read_bytes(),str(file),"exec"),scope)
    scope["worker"](home,"036",lane)


def run():
    approval=ref(AREA/"development/review.json");assert read(checked(approval))["eligible"] is True
    commitment=ref(PANEL/"commitment.json");plan=read(checked(commitment));candidate=plan["candidate"]
    previous=ref(AREA/"gate/end.json")
    assert read(checked(previous))["candidate"]==candidate
    RUN.mkdir(parents=True,exist_ok=True);out=RUN/"036";out.mkdir(exist_ok=True)
    end=RUN/"end.json"
    if end.exists():
        assert read(checked(read(end)["registration"]))["candidates"]=={"036":candidate}
        return ref(end)
    public=checked(plan["public"]);records={q["id"]:q["record"] for q in read(public)}
    assert len(records)==24
    source=RUN/"records.sqlite"
    with closing(sqlite3.connect(source)) as db,db:
        if not db.execute("select 1 from sqlite_master where name='records'").fetchone():
            db.execute("create table records(id text primary key,body text not null)")
            db.executemany("insert into records values(?,?)",records.items())
        assert dict(db.execute("select id,body from records"))==records
    old=OUT.parent/"remediation-037/model-capability/blind-native-035"
    worker_pin=read(old/"registration.json")["worker"];checked(worker_pin)
    subject=ref(AREA/"trial-weight-registration.json");descriptor=read(checked(subject))
    assert descriptor["previous_descriptor"]==plan["descriptor"] and descriptor["candidate"]==candidate
    reg=RUN/"registration.json"
    enrollment=immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else engine.now(),
        track="order-capability",candidates={"036":candidate},admission=approval,predecessor=previous,
        commitment=commitment,public=plan["public"],source=ref(source),runner=ref(SELF),worker=worker_pin,worker_origin=ref(DRIVER),
        scorer=ref(SELF.with_name("verify_order_transfer_040.py")),descriptor=subject,supply=descriptor["source"],
        model_adapter=descriptor["adapter"],weights=plan["model_sha256"],impact=ref(checked(candidate).parent.parent/"impact.json"),
        slots=1,n=288,arms=engine.ARMS,modes=engine.MODES))
    start=out/"start.json";immutable(start,dict(registration=enrollment,started=read(start)["started"] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix="eaief-order-transfer-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(candidate);engine.candidate_env.stage(home,"trial")
        shutil.copyfile(public,home/"public.json");shutil.copyfile(source,home/"records.sqlite")
        for lane in range(3):
            with (out/f"lane-{lane}.log").open("ab") as log:
                subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,str(lane)],cwd=engine.TEMP,stdout=log,stderr=log,check=True)
    dbs=sorted(out.glob("lane-*.sqlite"));assert len(dbs)==3
    for file in dbs:
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("select count(*) from cells").fetchone()==(96,)
    summary=out/"end.json";batch=immutable(summary,dict(registration=enrollment,candidate=candidate,started=read(start)["started"],
        ended=read(summary)["ended"] if summary.exists() else engine.now(),raw=[ref(p) for p in dbs]))
    return immutable(end,dict(registration=enrollment,versions={"036":batch},sealed_at=engine.now()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:print(run())
