"""Execute one registered object on sealed business cases through the installed ContextService."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from inspect import getsource
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_retrieval_blind_032 import engine, DRIVER
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def locations(track,version):
    if track not in ("rendering","model-capability"):
        raise ValueError("Unknown trial object")
    panel=OUT.parent/"remediation-037"/track/"blind"
    name="blind-native-"+version+("-retry" if track=="rendering" and version=="035" else "")
    return panel,panel.parent/name


def worker(track,version,home,lane):
    panel,run=locations(track,version)
    protocol=read(run/"registration.json")
    assert protocol["runner"]==ref(Path(__file__).resolve())
    if track=="model-capability":
        from system_capability_gate_037 import bind_host
        bind_host(home)
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and "independent-oracles" in Path(args[0]).parts:
            raise PermissionError("The native model consumes staged public inputs only")
    sys.addaudithook(guard)
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    code=checked(protocol["worker"]).read_bytes()
    namespace={**vars(engine),"RUN":run,"PANEL":panel}
    exec(compile(code,str(run/"worker.py"),"exec"),namespace)
    namespace["worker"](home,version,lane)


def run(track,version):
    panel,run=locations(track,version)
    commitment=ref(panel/"commitment.json")
    plan=read(checked(commitment))
    assert version.isdigit() and len(version)==3
    archive=ref(OUT.parent/("release-"+version)/"candidate/EAIEF-REF.zip")
    if track=="model-capability" or version=="035":
        assert archive==plan["anchor_package"]
    run.mkdir(parents=True,exist_ok=True)
    end=run/"end.json"
    if end.exists():
        result=read(end)
        assert read(checked(result["registration"]))["candidates"]=={version:archive}
        return ref(end)
    public=checked(plan["public"]);qs=read(public)
    assert len(qs)==24
    source=run/"records.sqlite"
    with closing(sqlite3.connect(source)) as db,db:
        if not db.execute("select 1 from sqlite_master where name='records'").fetchone():
            db.execute("create table records(id text primary key, body text not null)")
            db.executemany("insert into records values(?,?)",[(q["id"],q["record"]) for q in qs])
        assert dict(db.execute("select id,body from records"))=={q["id"]:q["record"] for q in qs}
    original=getsource(engine.worker)
    needle="fetchone()[0]==18:"
    assert original.count(needle)==1
    code=original.replace(needle,"fetchone()[0]==len(questions)*3:").encode()
    path=run/"worker.py"
    if not path.exists():path.write_bytes(code)
    assert path.read_bytes()==code
    extra={}
    if track=="model-capability":
        extra=dict(supply=ref(panel.parent/"supply/receipt.json"),descriptor=ref(panel.parent/"trial-weight-registration.json"),
                   model_adapter=ref(Path(__file__).with_name("system_capability_gate_037.py")))
        assert read(checked(extra["supply"]))["sha256"]==read(checked(extra["descriptor"]))["assets"]["weights"]==plan["model_sha256"]
    elif version=="035":
        extra["prior_startup_failure"]=ref(panel.parent/"blind-native-035/registration.json")
        extra["startup_logs"]=[ref(p) for p in sorted((panel.parent/"blind-native-035/035").glob("lane-*.log"))]
    elif version!="035":
        extra["impact"]=ref(checked(archive).parent.parent/"impact.json")
    reg=run/"registration.json"
    slots=1 if track=="model-capability" else 3
    registration=immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else engine.now(),track=track,
        candidates={version:archive},commitment=commitment,public=plan["public"],source=ref(source),runner=ref(Path(__file__).resolve()),
        worker=ref(path),worker_origin=ref(DRIVER),weights=plan["model_sha256"],slots=slots,n=288,
        arms=engine.ARMS,modes=engine.MODES,**extra))
    out=run/version;out.mkdir(exist_ok=True)
    start=out/"start.json"
    immutable(start,dict(registration=registration,started=read(start)["started"] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix="eaief-037-transfer-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        engine.candidate_env.CANDIDATE=checked(archive);engine.candidate_env.stage(home,"trial")
        shutil.copyfile(public,home/"public.json");shutil.copyfile(source,home/"records.sqlite")
        def launch(i):
            with (out/f"lane-{i}.log").open("ab") as log:
                subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",track,version,home,str(i)],
                               cwd=engine.TEMP,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=slots) as pool:list(pool.map(launch,range(3)))
    files=sorted(out.glob("lane-*.sqlite"))
    for f in files:
        with closing(sqlite3.connect(f.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("select count(*) from cells").fetchone()[0]==96
    assert len(files)==3
    summary=out/"end.json"
    group=immutable(summary,dict(registration=registration,candidate=archive,started=read(start)["started"],
        ended=read(summary)["ended"] if summary.exists() else engine.now(),raw=[ref(f) for f in files]))
    return immutable(end,dict(registration=registration,versions={version:group},sealed_at=engine.now()))


if __name__=="__main__":
    if sys.argv[1]=="worker":worker(sys.argv[2],sys.argv[3],Path(sys.argv[4]).resolve(),int(sys.argv[5]))
    else:print(run(*sys.argv[1:]))
