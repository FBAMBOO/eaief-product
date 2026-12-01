"""Run the currently installed short workflow, budget and concrete effect reconciliation as distinct native trials."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import gettempdir,TemporaryDirectory
import os,subprocess,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,save,read,now
from system_findings_state_audit import SCRIPTS
from system_trace_release import SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

def run(label):
    assert label in ("021","022")
    home=BASE/("release-"+label);receipt=read(BASE/"review"/("installed-reference-"+label+".json"));package=ROOT/receipt["candidate"]["path"]
    root=home/"workflow-impact";root.mkdir(exist_ok=True);out=root/("run-%03d"%(len(list(root.glob("run-*")))+1));out.mkdir()
    prior=BASE/"release-018/findings-state-audit/run-001/protocol.json";groups=("short","budget","reconcile")
    jobs={group:ref(ROOT/SCRIPTS[group]) for group in groups};ledger=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/ledger["path"])
    assert book["nodes"]["S-SCOPE-W12-F17"]["state"]=="AUTO_ADMITTED"
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(package),registered_at=now(),driver=ref(Path(__file__).resolve()),ledger=ledger,dataset=ref(ROOT/".runtime/verified/F11/tests/acceptance_tests.json"),original=ref(prior),jobs=jobs,node="W12-F17",criteria="Re-run the 46/54/41 previously registered source, workflow and budget observations on the same audit-DDL candidate. Verify idempotency, independent effect recovery, authorization and the unresolved effect through physical databases."))
    reg=ref(out/"protocol.json");opened=now();temp=Path(gettempdir());pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    def execute(name):
        target=out/name;target.mkdir();begin=now()
        with TemporaryDirectory(prefix="f17impact-",ignore_cleanup_errors=True) as tmp:
            tree=Path(tmp).resolve();candidate_env.CANDIDATE=package;candidate_env.stage(tree,"trial")
            script=tree/SCRIPTS[name];assert ref(ROOT/SCRIPTS[name])==jobs[name]
            if not script.exists():script.parent.mkdir(parents=True,exist_ok=True);script.write_bytes((ROOT/SCRIPTS[name]).read_bytes())
            assert script.read_bytes()==(ROOT/SCRIPTS[name]).read_bytes()
            args=[tree/".runtime/verified"]+([pg] if name!="budget" else [])+[target/"raw"]
            proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",script,*args],env=dict(os.environ,TEMP=str(temp),TMP=str(temp)),cwd=tree,capture_output=True,timeout=1400)
            (target/"process.log").write_bytes(proc.stderr+proc.stdout)
        save(target/"end.json",dict(registration=reg,candidate=ref(package),started_at=begin,ended_at=now(),code=proc.returncode,raw=[ref(f) for f in sorted(target.rglob("*")) if f.is_file()]))
        return proc.returncode
    with ThreadPoolExecutor(max_workers=3) as pool:statuses=dict(zip(groups,pool.map(execute,groups)))
    save(out/"execution.json",dict(registration=reg,candidate=ref(package),started_at=opened,ended_at=now(),exit_codes=statuses,groups={n:ref(out/n/"end.json") for n in groups}))
    if any(statuses.values()):raise RuntimeError(statuses)
    print(out,flush=True)
if __name__=="__main__":run(sys.argv[1])
