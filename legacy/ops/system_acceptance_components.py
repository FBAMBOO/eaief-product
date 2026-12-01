"""Run reference analytics and catalog components under the frozen acceptance cards."""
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

SUITES={
    "AC01":("tests/system/isolated_numeric_cases.py",["W12-A01"]),
    "AC09":("tests/system/isolated_numeric_cases.py",["W12-A09"]),
    "relations":("tests/catalog/relations.py",["W12-A03","W12-A04"]),
    "epochs":("tests/catalog/independent_epochs.py",["W12-A03","W12-A04"]),
    "changes":("tests/sources/ingestion.py",["W12-A02"]),
}


def run(suite):
    entry,nodes=SUITES[suite]
    pointer=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger=read(pointer)
    require(all(not ledger["nodes"][n]["waiting_on"] and ledger["nodes"]["S-SCOPE-"+n]["state"]=="AUTO_ADMITTED"
                for n in nodes),"Missing card admission")
    base=d.RUN/"acceptance"/suite
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    cards=ref(d.BASE/"tasks/session_cards.json")
    assets=[entry]
    if suite in ("relations","epochs","changes"):
        assets.append("tests/catalog/source_fixture.py")
    if suite=="changes":
        assets.append("tests/sources/scoped_fixture.py")
    clock=datetime.now(timezone.utc)
    plan=dict(revision=d.REVISION,candidate=ledger["reference_candidate"],ledger=pointer,nodes=nodes,
              scopes={n:ledger["nodes"]["S-SCOPE-"+n]["receipt"] for n in nodes},entry=entry,
              registered_at=clock.isoformat(),until=(clock+timedelta(minutes=30)).isoformat(),cards=cards,
              standard={c["id"]:c["system_cases"] for c in read(cards)["tasks"] if c["id"] in nodes},
              gold=ref(d.ROOT/".runtime/verified/F11/input_v1/pilot/actual_run.json"),isolation="Local synthetic product reference",
              runner=ref(Path(__file__).resolve()),assets=[ref(d.ROOT/a) for a in assets],stager=ref(Path(candidate_env.__file__)))
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    tmp=Path(gettempdir()).resolve()
    try:
        with TemporaryDirectory(prefix="e3val-",ignore_cleanup_errors=True) as temp:
            home=Path(temp).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            for asset in plan["assets"]:
                path=home/asset["path"]
                if not path.exists():
                    path.parent.mkdir(exist_ok=True,parents=True)
                    path.write_bytes(content(asset))
                require(path.read_bytes()==content(asset),"Different staged harness")
            args=([suite] if suite.startswith("AC") else [home/".runtime/verified",tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"])
            scratch=home/"isolated-output"
            sub=subprocess.run([tmp/"e3q11a/service/python.exe","-I","-B","-X","utf8",home/entry,*args,scratch],
                               cwd=home,capture_output=True,timeout=1400,env=dict(os.environ,TEMP=str(tmp),TMP=str(tmp)))
            atomic(out/"output.log",sub.stdout+sub.stderr)
            end.update(exit_code=sub.returncode,log=ref(out/"output.log"))
            require(sub.returncode==0,"Component failed: "+str(out/"output.log"))
            if suite.startswith("AC"):
                files=[scratch/(f"T-{suite}-{c}.json") for c in "PNR"]+[scratch/"manifest.json"]
            else:
                files=[f for f in scratch.glob("*.json*") if f.name in
                       ("checks.json","checks.jsonl","observations.json","traces.json","source-requests.json","panels.json")]
            require(files,"No observations")
            dest=out/"raw"
            dest.mkdir()
            for file in files:
                atomic(dest/file.name,file.read_bytes())
            end.update(outcome="OBSERVED",raw=[ref(dest/file.name) for file in files])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    run(sys.argv[1])
