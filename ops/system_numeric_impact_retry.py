"""Re-exercise the signed numeric, relational and temporal case paths on the installed relation repair."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,now,read,ref,save
import system_release_018_cards as panels
candidate_env=panels.candidate_env

SELF=Path(__file__).resolve()
TEMP=Path(gettempdir()).resolve()
PY=TEMP/"e3q11a/service/python.exe"
DATA=ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json"
PACKAGE=BASE/"release-020/candidate/EAIEF-REF.zip"
SCRIPTS={"AC01":"tests/system/isolated_numeric_cases.py","AC09":"tests/system/isolated_numeric_cases.py","A03-negative":"ops/system_evaluation_definition_gate.py","A03-versions":"ops/system_evaluation_018_original_cases.py","withdrawal":"ops/system_context_withdrawal.py","reordering":"ops/system_temporal_reordering.py"}
GROUPS=("catalog","epochs","time-boundary","temporal-replay")

def worker(tag,out):
    if tag in GROUPS:
        panels.PKG=PACKAGE
        return panels.worker(tag,out)=="OBSERVED"
    origin=ROOT/SCRIPTS[tag];folder=out/tag;folder.mkdir();start=now();code=-1
    try:
        with TemporaryDirectory(prefix="e3rel-impact-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=PACKAGE;candidate_env.stage(home,"trial")
            raw=folder/"raw";raw.mkdir()
            if tag in ("AC01","AC09"):
                staged=home/SCRIPTS[tag];staged.parent.mkdir(exist_ok=True,parents=True)
                if not staged.exists():staged.write_bytes(origin.read_bytes())
                assert staged.read_bytes()==origin.read_bytes();argv=[staged,tag,home/"numeric-result"]
            elif tag=="A03-negative":argv=[SELF,"original",home,raw]
            elif tag=="A03-versions":argv=[origin,home,raw/"version-pair.json"]
            else:argv=[origin,home,raw,DATA if tag=="withdrawal" else ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"]
            p=subprocess.run([PY,"-I","-B","-X","utf8",*argv],cwd=home,env=dict(os.environ,TEMP=str(TEMP),TMP=str(TEMP)),capture_output=True,timeout=1100)
            code=p.returncode;(folder/"output.log").write_bytes(p.stdout+p.stderr)
            if code==0 and tag in ("AC01","AC09"):
                for f in (home/"numeric-result").glob("*.json"):(raw/f.name).write_bytes(f.read_bytes())
    finally:
        save(folder/"end.json",dict(candidate=ref(PACKAGE),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit_code=code,raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
    return code==0

def run():
    root=BASE/"release-020/affected-cases";root.mkdir(exist_ok=True)
    out=root/("run-%03d"%(len(list(root.glob("run-*")))+1));out.mkdir()
    inherited=[BASE/"acceptance"/name/"run-002/registration.json" for name in ("AC01","AC09")]
    inherited +=[BASE/"evaluation/W12-A03-remediation-018/protocol.json",BASE/"evaluation/W12-A03-remediation-018/original-cases/protocol.json",BASE/"acceptance/context-withdrawal/run-001/registration.json",BASE/"acceptance/temporal-reordering/run-001/registration.json",*[panels.registration(k) for k in GROUPS]]
    const=[ref(ROOT/f) for f in dict.fromkeys(SCRIPTS.values())]
    ledger=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/ledger["path"])
    nodes=["W12-A01","W12-A09","W12-A03","W12-A04","W12-F12"]
    assert all(book["nodes"]["S-SCOPE-"+node]["state"]=="AUTO_ADMITTED" for node in nodes)
    assert read(BASE/"review/installed-reference-020.json")["candidate"]==ref(PACKAGE)
    save(out/"protocol.json",dict(previous_attempt=ref(root/"run-001/end.json"),retry_reason="Pass a new output path to the original CLI; run-001 pre-created that directory and both suites exited before running their cases.",revision="CR-F2-005",registered_at=now(),candidate=ref(PACKAGE),nodes=nodes,ledger=ledger,task_scopes={k:book["nodes"]["S-SCOPE-"+k]["receipt"] for k in nodes},dataset=ref(DATA),driver=ref(SELF),prior_protocols=[ref(x) for x in inherited],fixtures=const+[ref(Path(panels.__file__)),ref(Path(candidate_env.__file__))],groups={k:ref(panels.registration(k)) for k in GROUPS},original_numeric_gold=read(inherited[0])["gold"],original_relation_regression=ref(BASE/"release-020/relations/run-001/execution.json"),criteria="Original P/N/R numeric/ontology and paired inputs; ordinary relation identity, aggregation, version and invalidation checks; authorized chronology, old evidence, TTL and physical out-of-order source arrivals.",isolation="New isolated package instance per task, same frozen synthetic reference inputs."))
    started=now()
    groups=["AC01","AC09"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        oks=list(pool.map(lambda n:worker(n,out),groups))
    save(out/"end.json",dict(candidate=ref(PACKAGE),registration=ref(out/"protocol.json"),started_at=started,ended_at=now(),groups={k:ref(out/k/"end.json") for k in groups},outcomes=dict(zip(groups,oks))))
    if not all(oks):raise RuntimeError(dict(zip(groups,oks)))
    print(out,flush=True)

if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="original":
        import system_evaluation_definition_gate as origin
        origin.folder=lambda _:Path(sys.argv[3])
        origin.execute(Path(sys.argv[2]),"W12-A03")
    else:run()
