"""Enroll both predefined outcomes and replay the eligible original 040 identity questions on 036/14B."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_identity_transfer_040 import engine
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
HISTORY=OUT.parent/"remediation-040/identity-transfer"
CAP=OUT.parent/"remediation-040/model-14b"
AREA=OUT.parent/"remediation-041/identity-14b"
DESCRIPTOR=CAP/"trial-weight-registration.json"
GATES={"original":(CAP/"original/end.json",CAP/"original/review.json"),
       "transfer":(CAP/"transfer/blind-native-036/end.json",CAP/"transfer/review.json")}


def protocol():
    AREA.mkdir(exist_ok=True,parents=True)
    previous=read(HISTORY/"blind-native-036/registration.json")
    study=read(CAP/"evaluation-protocol.json");subject=read(DESCRIPTOR)
    assert study["descriptor"]==ref(DESCRIPTOR) and subject["candidate"]==previous["candidates"]["036"]
    executable=read(OUT.parent/"remediation-041/identity-regression/registration.json")["generated_worker"]
    public=read(checked(previous["public"]))
    target=[]
    for item in public:
        query=set(re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",item["question"]).groups())
        findings=[json.loads(l[len("Final pair finding "):])["pair"] for l in item["record"].splitlines() if l.startswith("Final pair finding ")]
        if findings and all(set(pair)!=query for pair in findings):target.append(item)
    assert len(public)==24 and len(target)==6
    samples=dict(all_24=previous["public"],other_6=immutable(AREA/"other-6-public.json",target))
    path=AREA/"protocol.json"
    if not path.exists():assert not any(g[1].exists() for g in GATES.values())
    return immutable(path,dict(registered_at=read(path)["registered_at"] if path.exists() else engine.now(),
        program=ref(SELF),scorer=ref(SELF.with_name("verify_known_identity_14b_041.py")),
        subject=ref(DESCRIPTOR),candidate=subject["candidate"],adapter=subject["adapter"],asset_review=subject["asset_review"],
        upstream=ref(CAP/"evaluation-protocol.json"),upstream_reviewer=study["reviewer"],
        predecessor_locations={k:[v.relative_to(OUT.parents[3]).as_posix() for v in vals] for k,vals in GATES.items()},
        history=ref(HISTORY/"blind-native-036/end.json"),history_score=ref(HISTORY/"review/identity-case-review.json"),
        source=previous["source"],original_public=previous["public"],public_branches=samples,worker=executable,original_worker=previous["worker"],
        cases=dict(all_24=288,other_6=72),criteria="Use all_24 only when both original and independent transfer on the same 14B subject pass both registered budgets. Otherwise test the entire other-pair stratum, using six previously issued items selected on source semantics alone. Both arms, both budgets, all three rotations get fresh 14B responses regardless of earlier 7B receipts.",
        statistic="All 24: six original semantic families as clusters, 10000 resamples with seed 9246, lower bound at sorted index 249 >= -0.05, separately per budget. Targeted 6: descriptive full-minus-baseline and dispositions per family; no whole-panel noninferiority verdict or F4 promotion.",
        controls=dict(cpu=8,batch=8,parallel=1,input_plus_output=1024,output_cap=2,external_usd=0)))


def admission():
    plan=read(checked(protocol()));gates={}
    for name,(sealed,grade) in GATES.items():
        end=ref(sealed);report=ref(grade);raw=read(checked(report))
        assert raw["descriptor"]==plan["subject"] and raw["program"]==plan["upstream_reviewer"]
        assert end in raw.values()
        flags={m:(raw["regimes"][m]["noninferior"] if name=="original" else raw["comparisons"][m]["contrasts"]["036_retrieval"]["noninferior"]) for m in ("fixed","free")}
        assert raw["all_noninferior"]==all(flags.values())
        gates[name]=dict(raw=end,review=report,flags=flags)
    branch="all_24" if all(all(g["flags"].values()) for g in gates.values()) else "other_6"
    reg=AREA/"registration.json";d=read(checked(plan["subject"]))
    return immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else engine.now(),
        protocol=ref(AREA/"protocol.json"),gates=gates,branch=branch,public=plan["public_branches"][branch],
        source=plan["source"],descriptor=plan["subject"],candidates={"036":plan["candidate"]},weights=d["assets"]["weights"],
        n=plan["cases"][branch],model_adapter=plan["adapter"],worker=plan["worker"]))


def worker(home):
    reg=read(AREA/"registration.json");subject=read(checked(reg["descriptor"]))
    assert subject["adapter"]==reg["model_adapter"] and subject["candidate"]==reg["candidates"]["036"]
    runpy.run_path(str(checked(reg["model_adapter"])))["bind"](home)
    def protect(event,args):
        if event=="open" and isinstance(args[0],str) and "independent-oracles" in Path(args[0]).parts:
            raise PermissionError("Only staged questions and source records are in the inference path")
    sys.addaudithook(protect)
    keys={(q["id"],m,a,s) for q in read(home/"public.json") for m in ("fixed","free") for a in ("D_full","baseline") for s in (42,43,44)}
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    ns={**vars(engine),"RUN":AREA,"PANEL":HISTORY/"blind","changed":keys}
    file=checked(reg["worker"]);exec(compile(file.read_bytes(),str(file),"exec"),ns);ns["worker"](home,"036",0)


def active():
    import psutil
    return any((p.info["name"] or "").casefold()=="llama-server.exe" for p in psutil.process_iter(["name"]))


def observe_worker(pid,regpin):
    import psutil
    subject=read(checked(read(checked(regpin))["descriptor"]))
    weight=Path(read(checked(read(checked(subject["source"]))["parts"][0]))["path"])
    raw=next((p for p in psutil.Process(pid).children(recursive=True) if p.name().casefold()=="llama-server.exe"),None)
    if raw is None:return
    args=raw.cmdline()
    assert Path(args[args.index("-m")+1]).samefile(weight)
    flags={k:args[args.index(k)+1] for k in ("--host","--port","-c","-t","-tb","-np")}
    listeners=[(c.laddr.ip,c.laddr.port) for c in raw.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
    if not listeners:return
    live=[p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").casefold()=="llama-server.exe"]
    assert live==[raw.pid] and listeners==[("127.0.0.1",int(flags["--port"]))] and tuple(flags[k] for k in ("--host","-c","-t","-tb","-np"))==("127.0.0.1","1025","8","8","1")
    immutable(AREA/"operating-system-receiver.json",dict(at=engine.now(),registration=regpin,pid=raw.pid,ppid=raw.ppid(),weight=str(weight),flags=flags,listeners=listeners))


def run(wait=False):
    protocol()
    if wait:
        while not all(f.exists() for gate in GATES.values() for f in gate) or active():time.sleep(15)
    regpin=admission();r=read(checked(regpin));out=AREA/"036";out.mkdir(exist_ok=True)
    if (AREA/"end.json").exists():return ref(AREA/"end.json")
    if active():raise RuntimeError("The preceding native receiver is active")
    start=AREA/"start.json";immutable(start,dict(registration=regpin,started=read(start)["started"] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix="eaief-14b-known-identity-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(r["candidates"]["036"]);engine.candidate_env.stage(home,"trial")
        shutil.copyfile(checked(r["public"]),home/"public.json");shutil.copyfile(checked(r["source"]),home/"records.sqlite")
        with (AREA/"native.log").open("ab") as f:
            with subprocess.Popen([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=engine.TEMP,stdout=f,stderr=f) as process:
                while process.poll() is None and not (AREA/"operating-system-receiver.json").exists():
                    observe_worker(process.pid,regpin);time.sleep(1)
                status=process.wait()
                if status:raise RuntimeError("Isolated native worker exited: "+str(status))
            assert (AREA/"operating-system-receiver.json").exists()
    raw=out/"lane-0.sqlite"
    with closing(sqlite3.connect(raw.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:assert db.execute("select count(*) from cells").fetchone()==(r["n"],)
    return immutable(AREA/"end.json",dict(registration=regpin,started=ref(start),sealed_at=engine.now(),raw=ref(raw),n=r["n"],os_receiver=ref(AREA/"operating-system-receiver.json")))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]).resolve())
    elif sys.argv[1:]==["register"]:print(protocol())
    else:print(run(sys.argv[1:]==["wait"]))
