"""Set one as-built release alongside its three existing role-specific publication workflows."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_release_018_cards as cards
import system_findings_state_audit as findings
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
from system_release_018_checks import SELF as ANALYSIS_CHECKS
SELF=Path(__file__).resolve()

def run(ver,attempt):
    release,pkg=paths(ver);out=release/"audit-publication"/attempt;out.mkdir(parents=True)
    cards.PKG=pkg
    knowledge=("knowledge","knowledge-revisions","purpose-restore")
    original=BASE/"release-018/findings-state-audit/run-001/protocol.json"
    with ZipFile(pkg) as z:
        dispatch_root="evidence/admission/project-development/dispatch/"
        dispatch=dispatch_root+json.loads(z.read(dispatch_root+"current.json"))["dispatch"]["path"]
    files=["tests/ui/review_ops_browser.py",findings.SCRIPTS["draft"],dispatch]
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),candidate=ref(pkg),node="W12-F32",ledger=read(BASE/"dispatch/current.json")["ledger"],
        groups={g:ref(cards.registration(g)) for g in knowledge},driver=ref(SELF),receipts=[ref(original),ref(BASE/"release-018/regression/run-001/protocol.json"),ref(release/"audit-retention/run-001/execution.json")],
        test_code=[ref(Path(findings.__file__)),ref(Path(cards.__file__)),ref(ANALYSIS_CHECKS),*[ref(ROOT/k) for k in files]],
        expected="Real distinct approval signatures and rejection on audit-write fault, independent SQLite cold restore, exact 29 U05 checks, 333 knowledge checks, versioned withdrawal and cold restore, and full 21-step CASE-01 normal publication with authorized trace readback."))
    reg=ref(out/"protocol.json");start=now();save(out/"start.json",dict(candidate=ref(pkg),registration=reg,started_at=start))
    def extra(group):
        folder=out/group;folder.mkdir();stamp=now()
        with TemporaryDirectory(prefix="auditpub-",ignore_cleanup_errors=True) as temp:
            home=Path(temp).resolve();cards.candidate_env.CANDIDATE=pkg;cards.candidate_env.stage(home,"trial")
            for f in files:
                dest=home/f;dest.parent.mkdir(parents=True,exist_ok=True)
                if not dest.exists():shutil.copyfile(ROOT/f,dest)
                assert dest.read_bytes()==(ROOT/f).read_bytes()
            tt=Path(gettempdir()).resolve();pg=tt/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
            raw=folder/"raw";env={**os.environ,"TMP":str(tt),"TEMP":str(tt)}
            if group=="draft":
                commands=[[home/findings.SCRIPTS["draft"],"U05",home/".runtime/verified",pg,tt/"e3q11a/dbt/python.exe",tt/"e3q11c/dbt/python.exe",sys.executable,tt/"eaief_e2_reportviewer_packages",tt/"eaief-e3-rdl-schema-1125",raw]]
            elif group=="audit":
                raw.mkdir();commands=[[Path(findings.__file__),"audit",home,raw]]
            else:
                env["EAIEF_TRACE_READ_TOKEN"]=secrets.token_urlsafe(32)
                commands=[[home/"integrations/20261130/analysis-cases/run.py","CASE-01",raw],[ANALYSIS_CHECKS,"reader",home,raw]]
            codes=[]
            for i,command in enumerate(commands):
                p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*command],env=env,cwd=ROOT,capture_output=True,timeout=840)
                (folder/("step-"+str(i)+".log")).write_bytes(p.stdout+p.stderr);codes.append(p.returncode)
                if p.returncode:break
        save(folder/"end.json",dict(candidate=ref(pkg),registration=reg,started_at=stamp,ended_at=now(),exit_codes=codes,
            raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
        return "OBSERVED" if not any(codes) else "ERROR"
    groups=["audit","draft","formal",*knowledge]
    with ThreadPoolExecutor(3) as pool:
        states=dict(zip(groups,pool.map(lambda g:cards.worker(g,out) if g in knowledge else extra(g),groups)))
    save(out/"execution.json",dict(registration=reg,candidate=ref(pkg),started_at=start,ended_at=now(),states=states,
        raw=[ref(out/g/"end.json") for g in groups]))
    assert set(states.values())=={"OBSERVED"},states
if __name__=="__main__":run(*sys.argv[1:])

