"""Replay original 005 temporal, conditional, knowledge and host predicates on installed release 018."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,now,read,ref,save
from system_trace_release import SERVICE,paths
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

RELEASE,PKG=paths("018")
OLD=BASE/"acceptance"
SELF=Path(__file__).resolve()
AC15=BASE/"evaluation/W12-A15-N-016-r2/protocol.json"
GROUPS=("catalog","epochs","time-boundary","temporal-replay","gates","knowledge","knowledge-withdrawal","purpose-restore","knowledge-revisions","host-r2")


def registration(name):
    return AC15 if name=="knowledge-revisions" else OLD/name/"run-001/registration.json"


def measures(group,folder):
    if group in ("catalog","epochs","knowledge","gates","host-r2"):
        record=read(folder/("native/checks.json" if group=="host-r2" else "raw/checks.json"))
        expected={"catalog":12,"epochs":13,"knowledge":333,"gates":42,"host-r2":43}[group]
        assert len(record)==expected and all(v["passed"] and v.get("actual",v.get("observed"))==v["expected"] for v in record)
        if group=="host-r2":
            after=read(folder/"host-paths.json")
            assert after["sidecar"]["observation"]==after["direct"]==after["hook"][0] and after["sidecar"]["pid"]!=after["parent_pid"]
        return dict(assertions=len(record),counts=dict(Counter(v.get("case",group) for v in record)))
    v=read(folder/("raw.json" if group=="knowledge-revisions" else "native.json"))
    if group=="time-boundary":
        assert [r.get("value") for r in v["records"]]==[7,9,9,None]
        assert v["after"]["results"][v["atom"]]["status"]=="stale" and v["receiver_calls"]==0
    if group=="purpose-restore":
        assert v["initial"]==v["after"] and v["removed_source_rows"]==1 and v["restored"]==v["physical_rows"]==0 and len(v["refusals"])==4
    if group=="knowledge-revisions":
        assert len(v["events"])==16 and all(v["checks"].values()) and (v["cache_before"],v["cache_after"])==(1,0)
    if group=="knowledge-withdrawal":
        assert all(a["restored"]==a["remaining"]==0 and a["refusal"] for a in v.values())
    return dict(raw=ref(folder/("raw.json" if group=="knowledge-revisions" else "native.json")))


def worker(group,out):
    folder=out/group;folder.mkdir();registered=read(registration(group));stamp=now()
    temp=Path(gettempdir()).resolve();pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    info=[];summary={}
    try:
        with TemporaryDirectory(prefix="study18-",ignore_cleanup_errors=True) as scratch:
            home=Path(scratch).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
            assets=registered.get("assets",[])
            if isinstance(assets,dict):assets=list(assets.values())
            for r in assets:
                assert ref(ROOT/r["path"])==r
                dest=home/r["path"];dest.parent.mkdir(parents=True,exist_ok=True)
                if not dest.exists():shutil.copyfile(ROOT/r["path"],dest)
                assert dest.read_bytes()==(ROOT/r["path"]).read_bytes()
            if group in ("time-boundary","temporal-replay","knowledge-withdrawal"):
                script,data=[registered[n] for n in ("fixture","dataset")]
                assert ref(ROOT/script["path"])==script and ref(ROOT/data["path"])==data
                commands=[[ROOT/script["path"],home,folder,ROOT/data["path"]]]
            elif group=="purpose-restore":commands=[[home/assets[0]["path"],home,folder]]
            elif group=="knowledge-revisions":
                assert ref(ROOT/registered["driver"]["path"])==registered["driver"]
                commands=[[SELF,"knowledge",home,folder]]
            elif group=="host-r2":
                commands=[[home/assets[1]["path"],home/".runtime/verified",pg,temp/"e3q11a/dbt/python.exe",folder/"native"],
                          [home/assets[0]["path"],"worker",home,folder]]
            else:
                target=home/registered["entry"]
                args={"knowledge":[home/".runtime/verified"],"epochs":[home/".runtime/verified",pg]}.get(group,[])
                commands=[[target,*args,folder/"raw"]]
            for i,command in enumerate(commands):
                start=now()
                p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*command],cwd=ROOT,capture_output=True,timeout=840,
                                 env=dict(os.environ,TEMP=str(temp),TMP=str(temp)))
                log=folder/("step-%d.log"%i);log.write_bytes(p.stdout+p.stderr)
                info.append(dict(started_at=start,ended_at=now(),code=p.returncode,log=ref(log)))
                if p.returncode:raise ValueError("see "+str(ref(log)))
        summary=measures(group,folder);status="OBSERVED"
    except Exception as e:
        status="ERROR";summary["error"]=str(e)
    save(folder/"end.json",dict(registration=ref(out/"protocol.json"),candidate=ref(PKG),started_at=stamp,ended_at=now(),
        group=group,status=status,summary=summary,commands=info,raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
    return status


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    previous=ref(BASE/"dispatch/current.json");ledger=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/ledger["path"])
    assert book["reference_candidate"]==ref(PKG)
    tasks=["W12-"+i for i in ("A04","A06","A07","A08","A14","A15","A16")]+["W11-U04"]
    statuses={n:{"state":book["nodes"][n]["state"],"waiting_on":book["nodes"][n]["waiting_on"]} for n in tasks}
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),candidate=ref(PKG),ledger=ledger,
        tasks=tasks,upstream_state=statuses,groups={g:ref(registration(g)) for g in GROUPS},driver=ref(SELF),
        previous_018=[ref(RELEASE/"regression/run-001"/g/"end.json") for g in ("U04","A04","Gates")],
        criteria=ref(ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"),
        scope="Synthetic technical qualification with original role-separated data, published source and gate cases, public interface and cold restore. Current task admission remains governed by the recorded dependency graph. Direct original P/N/R outputs; no third-party site, enterprise data or real user identity.",
        expected=dict(catalog=12,epochs=13,gates=42,knowledge=333,host=43,publication_revisions=16,
            observed_boundary=[7,9,9,None],recipient_after_restore=0,normal_host_routes=["SDK","MCP","hook","sidecar"])))
    op=now();reg=ref(out/"protocol.json");save(out/"start.json",dict(started_at=op,registration=reg,candidate=ref(PKG)))
    with ThreadPoolExecutor(3) as pool:states=dict(zip(GROUPS,pool.map(lambda g:worker(g,out),GROUPS)))
    save(out/"execution.json",dict(registration=reg,candidate=ref(PKG),started_at=op,ended_at=now(),
        groups={g:ref(out/g/"end.json") for g in GROUPS},states=states,review="pending independent technical review and DAG conditions"))
    if set(states.values())!={"OBSERVED"}:raise ValueError(states)


if __name__=="__main__":
    if sys.argv[1]=="knowledge":
        import system_evaluation_ac15_negative as validation
        validation.OUT=Path(sys.argv[3]);validation.execute(Path(sys.argv[2]))
    else:run(RELEASE/"cards"/sys.argv[1])

