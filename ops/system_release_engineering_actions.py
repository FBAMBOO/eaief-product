"""Use the original active-candidate permit guard for CASE03, CASE05 and their action acceptance panels."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
SPECS={"CASE-03":("W12-T07","tests/system/cases/CASE-03/run_case.py"),
       "CASE-05":("W12-T09","tests/system/cases/CASE-05/run_case.py"),
       "AC-12":("W12-A12","tests/system/acceptance/AC-12/run.py"),
       "AC-13":("W12-A13","tests/system/acceptance/AC-13/run.py")}
def run(ver,attempt):
    base,pkg=paths(ver);ledger=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/ledger["path"])
    if book["reference_candidate"]!=ref(pkg):raise RuntimeError("Original test guard requires this exact active candidate")
    out=base/"engineering-and-actions"/attempt;out.mkdir(parents=True)
    assets={p:ref(ROOT/p) for _,p in SPECS.values()}
    for path in ("tests/system/acceptance/action_cases.py","tests/system/cases/CASE-03/oracle.json"):
        assets[path]=ref(ROOT/path)
    assets["tests/system/permit_guard.py"]=ref(ROOT/"ops/system_test_permit.py")
    nodes=[k for k,p in SPECS.values()];scopes={}
    for n in nodes:
        scope=book["nodes"]["S-SCOPE-"+n]
        assert not book["nodes"][n]["waiting_on"] and scope["state"]=="AUTO_ADMITTED"
        scopes[n]=scope["receipt"]
    specfile=ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"
    start=datetime.now(timezone.utc)
    save(out/"registration.json",dict(revision="CR-F2-005",registered_at=start.isoformat(),until=(start+timedelta(minutes=45)).isoformat(),
        candidate=ref(pkg),ledger=ledger,nodes=nodes,scopes=scopes,assets=assets,runner=ref(SELF),definition=ref(specfile),
        criteria={c["id"]:c.get("system_cases",c.get("case_spec")) for c in read(specfile)["tasks"] if c["id"] in nodes},
        expected="Original rubric, 21-step end-to-end engineering and action cases, ordered P/N/R direct source and receiver observations, independent local release receipts, original current-candidate permit at start and finish."))
    reg=ref(out/"registration.json");opening=now();save(out/"start.json",dict(candidate=ref(pkg),registration=reg,started_at=opening))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    def group(name):
        begin=now();folder=out/name;folder.mkdir()
        with TemporaryDirectory(prefix="guarded024-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
            for to,record in assets.items():
                p=home/to;p.parent.mkdir(parents=True,exist_ok=True)
                if not p.exists():shutil.copyfile(ROOT/record["path"],p)
                assert p.read_bytes()==(ROOT/record["path"]).read_bytes(),to
            tt=Path(gettempdir()).resolve();inputs=home/".runtime/verified";pg=tt/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
            env={**os.environ,"TMP":str(tt),"TEMP":str(tt),"EAIEF_TEST_REGISTRATION":str(out/"registration.json"),"EAIEF_TEST_REPOSITORY":str(ROOT)}
            args=[home/SPECS[name][1],inputs,pg]
            if name=="CASE-03":args += [tt/"e3q11c/dbt/python.exe",Path(sys.executable),tt/"eaief_e2_reportviewer_packages",tt/"eaief-e3-rdl-schema-1125"]
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args,folder/"raw"],env=env,cwd=ROOT,capture_output=True,timeout=1800)
            (folder/"process.log").write_bytes(p.stdout+p.stderr)
        save(folder/"end.json",dict(candidate=ref(pkg),registration=reg,started_at=begin,ended_at=now(),exit=p.returncode,raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
        return p.returncode
    with ThreadPoolExecutor(3) as pool:codes=dict(zip(SPECS,pool.map(group,SPECS)))
    save(out/"execution.json",dict(candidate=ref(pkg),registration=reg,started_at=opening,ended_at=now(),codes=codes,groups={k:ref(out/k/"end.json") for k in SPECS}))
    assert not any(codes.values()),codes
if __name__=="__main__":run(*sys.argv[1:])

