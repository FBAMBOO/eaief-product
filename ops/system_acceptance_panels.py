"""Execute native synthetic acceptance fixtures on the current admitted reference."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic, content, decode, encoded, read, ref, require
sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
import candidate_env

SYN="tests/system/acceptance/synthetic/"
PRIOR="evidence/W12-A12/formal-readback-001/scenario/"
PANELS={
    "orders":([12],"tests/system/acceptance/AC-12/run.py"),
    "recovery":([13],"tests/system/acceptance/AC-13/run.py"),
    "knowledge":([11,15,16],SYN+"knowledge_controls.py"),
    "catalog":([3,4],SYN+"catalog_revisions.py"),
    "source":([2],SYN+"source_lifecycle.py"),
    "gates":([5,6,8],SYN+"gate_context.py"),
    "trace":([17],SYN+"claim_trace.py"),
}


def run(panel):
    ids,entry=PANELS[panel]
    nodes=[f"W12-A{i:02d}" for i in ids]
    ledger_ref=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger=read(ledger_ref)
    scopes={}
    for node in nodes:
        scope=ledger["nodes"]["S-SCOPE-"+node]
        require(not ledger["nodes"][node]["waiting_on"] and scope["state"]=="AUTO_ADMITTED","Missing card admission: "+node)
        scopes[node]=scope["receipt"]
    base=d.RUN/"acceptance"/panel
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    assets={entry:entry}
    if panel in ("orders","recovery"):
        for name in ("tests/system/acceptance/action_cases.py","tests/system/cases/CASE-05/run_case.py"):
            assets[name]=name
        assets["tests/system/permit_guard.py"]="ops/system_test_permit.py"
    if panel=="source":
        for name in ("ingestion","scoped_fixture"):
            path=f"tests/sources/{name}.py"
            assets[path]=path
    if panel=="catalog":
        assets["tests/catalog/source_fixture.py"]="tests/catalog/source_fixture.py"
    if panel=="trace":
        path="evidence/W12-A12/independent-build003-001/reconcile.py"
        assets[path]=path
        for path in (d.ROOT/PRIOR).glob("*.json"):
            name=path.relative_to(d.ROOT).as_posix()
            assets[name]=name
    if panel=="gates":
        for name in (SYN+"discovery_race.py","evidence/W06-T03/independent-core-blind-001/released-inputs.json"):
            assets[name]=name
    cards=ref(d.BASE/"tasks/session_cards.json")
    selected={c["id"]:c["system_cases"] for c in read(cards)["tasks"] if c["id"] in nodes}
    start=datetime.now(timezone.utc)
    plan=dict(revision=d.REVISION,nodes=nodes,candidate=ledger["reference_candidate"],ledger=ledger_ref,scopes=scopes,
              registered_at=start.isoformat(),until=(start+timedelta(minutes=30)).isoformat(),isolation="Local synthetic, isolated packaged reference",
              criteria=selected,cards=cards,runner=ref(Path(__file__).resolve()),entry=entry,stager=ref(Path(candidate_env.__file__)),
              assets={target:ref(d.ROOT/source) for target,source in assets.items()})
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    tmp=Path(gettempdir()).resolve()
    service=tmp/"e3q11a/service/python.exe"
    try:
        candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
        with TemporaryDirectory(prefix="e3ac-",ignore_cleanup_errors=True) as folder:
            home=Path(folder).resolve()
            candidate_env.stage(home,"trial")
            for target,link in plan["assets"].items():
                path=home/target
                if path.exists():
                    require(path.read_bytes()==content(link),"Fixture shadows a different packaged file")
                else:
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(content(link))
            args=[service,"-I","-B","-X","utf8",home/entry]
            if panel in ("knowledge","orders","recovery"):
                args.append(home/".runtime/verified")
            if panel in ("orders","recovery"):
                args.append(tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin")
            proc=subprocess.run(args+[out/"raw"],cwd=home,capture_output=True,timeout=1500,
                                env=dict(os.environ,TEMP=str(tmp),TMP=str(tmp),EAIEF_TEST_REPOSITORY=str(d.ROOT),
                                         EAIEF_TEST_REGISTRATION=str(out/"registration.json")))
            atomic(out/"output.log",proc.stdout+proc.stderr)
            end.update(exit_code=proc.returncode,log=ref(out/"output.log"))
            require(proc.returncode==0,"Fixture failed: "+str(out/"output.log"))
        rows=decode((out/"raw/checks.json").read_bytes())
        require(rows and all(r["actual"]==r["expected"] and r["passed"] for r in rows),"Native predicate mismatch")
        end.update(outcome="OBSERVED",observations=len(rows),raw=[ref(p) for p in sorted((out/"raw").glob("*.json"))])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    run(sys.argv[1])
