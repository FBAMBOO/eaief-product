"""Execute the sealed 036/7B identity diagnostic using unchanged installed-product blind workers."""
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_order_transfer_040 as original
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-040/identity-transfer"
ORDER=OUT.parent/"remediation-040/order-capability"
PANEL=BASE/"blind"
RUN=BASE/"blind-native-036"
SELF=Path(__file__).resolve()
engine=original.engine


def protocol():
    f=BASE/"protocol.json";commitment=ref(PANEL/"commitment.json");c=read(checked(commitment))
    old=read(OUT.parent/"remediation-037/model-capability/blind-native-035/registration.json")
    w=old["worker"];checked(w)
    return immutable(f,dict(registered_at=read(f)["registered_at"] if f.exists() else engine.now(),
        candidate=c["candidate"],model=c["model_sha256"],subject=c["descriptor"],commitment=commitment,
        worker=w,runner=ref(SELF),normal_runner=ref(Path(original.__file__).resolve()),
        worker_origin=ref(original.DRIVER),scorer=ref(SELF.with_name("verify_identity_transfer_040.py")),
        comparator_review=ref(SELF.with_name("verify_retrieval_transfer_037.py")),
        operation="Independent synthetic diagnostic using original authorized product service, one 036/7B receiver; begin only after original and development native seals and slot handoff, even if the development screen misses its criteria."))


def run():
    design=protocol();d=read(checked(design));obj=read(checked(d["subject"]))
    previous=ref(ORDER/"gate/end.json");dev=ref(ORDER/"development/end.json")
    assert read(checked(previous))["candidate"]==d["candidate"]==obj["candidate"]
    commit=read(checked(d["commitment"]));assert obj["assets"]["weights"]==d["model"]==commit["model_sha256"]
    end=RUN/"end.json"
    if end.exists():
        assert read(checked(read(end)["registration"]))["protocol"]==design
        return ref(end)
    out=RUN/"036";out.mkdir(parents=True,exist_ok=True)
    public=checked(commit["public"]);records={q["id"]:q["record"] for q in read(public)};assert len(records)==24
    source=RUN/"records.sqlite"
    with closing(sqlite3.connect(source)) as db,db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='records'").fetchone():
            db.execute("CREATE TABLE records(id TEXT PRIMARY KEY,body TEXT NOT NULL)")
            db.executemany("INSERT INTO records VALUES(?,?)",records.items())
        assert dict(db.execute("SELECT id,body FROM records"))==records
    rp=RUN/"registration.json"
    reg=immutable(rp,dict(registered_at=read(rp)["registered_at"] if rp.exists() else engine.now(),track="identity-transfer",
        protocol=design,predecessor=previous,development_native_end=dev,candidates={"036":d["candidate"]},
        commitment=d["commitment"],public=commit["public"],source=ref(source),runner=d["runner"],
        worker=d["worker"],worker_origin=d["worker_origin"],scorer=d["scorer"],descriptor=d["subject"],
        supply=obj["source"],model_adapter=obj["adapter"],weights=d["model"],slots=1,n=288,arms=engine.ARMS,modes=engine.MODES))
    start=out/"start.json";immutable(start,dict(registration=reg,started=read(start)["started"] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix="eaief-036-identity-transfer-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(d["candidate"]);engine.candidate_env.stage(home,"trial")
        shutil.copyfile(public,home/"public.json");shutil.copyfile(source,home/"records.sqlite")
        for lane in range(3):
            with (out/f"lane-{lane}.log").open("ab") as log:
                subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,str(lane)],cwd=engine.TEMP,
                               stdout=log,stderr=log,check=True)
    files=sorted(out.glob("lane-*.sqlite"));assert len(files)==3
    for f in files:
        with closing(sqlite3.connect(f.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("SELECT count(*) FROM cells").fetchone()==(96,)
    fp=out/"end.json";group=immutable(fp,dict(registration=reg,candidate=d["candidate"],started=read(start)["started"],
        ended=read(fp)["ended"] if fp.exists() else engine.now(),raw=[ref(p) for p in files]))
    return immutable(end,dict(registration=reg,versions={"036":group},sealed_at=engine.now()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        original.PANEL,original.RUN,original.SELF=PANEL,RUN,SELF
        original.worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:print(protocol() if sys.argv[1:]==["register"] else run())
