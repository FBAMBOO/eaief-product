"""Execute a registered local acceptance fixture and retain an immutable run directory."""
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic,content,decode,encoded,read,ref,require
sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
import candidate_env


def run(node,case,script,data,standard):
    pointer=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    book=read(pointer)
    scope=book["nodes"]["S-SCOPE-"+node]
    require(not book["nodes"][node]["waiting_on"] and scope["state"]=="AUTO_ADMITTED","Missing reference admission")
    base=d.RUN/"acceptance"/case
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    clock=datetime.now(timezone.utc)
    plan=dict(revision=d.REVISION,candidate=book["reference_candidate"],node=node,ledger=pointer,scope=scope["receipt"],
              registered_at=clock.isoformat(),until=(clock+timedelta(minutes=15)).isoformat(),fixture=ref(script),dataset=ref(data),
              runner=ref(Path(__file__).resolve()),cards=ref(d.BASE/"tasks/session_cards.json"),standard=standard,isolation="Synthetic, local packaged candidate")
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        t=Path(gettempdir()).resolve()
        with TemporaryDirectory(prefix="e3scope-",ignore_cleanup_errors=True) as temp:
            home=Path(temp).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            staged=home/"registered-test.py"
            staged.write_bytes(content(plan["fixture"]))
            sub=subprocess.run([t/"e3q11a/service/python.exe","-I","-B","-X","utf8",staged,home,out,data],cwd=home,
                               env=dict(os.environ,TEMP=str(t),TMP=str(t)),capture_output=True,timeout=600)
            atomic(out/"output.log",sub.stdout+sub.stderr)
            require(sub.returncode==0,"See "+str(out/"output.log"))
        end.update(outcome="OBSERVED",raw=[ref(out/"native.json")])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    run("W12-A04","time-boundary",d.ROOT/"ops/system_time_boundary.py",d.ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json",
        "At adjacent effective dates select 7,9,9,None. Maximum evidence age is 300. Age 301 excludes the atom and blocks the task before delivery.")
