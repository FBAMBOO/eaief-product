"""Register and perform a supplemental source or host observation on the installed candidate."""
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


def run(name):
    key={"host-r2":"W12-A14","purpose-restore":"W12-A16"}[name]
    previous=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    book=read(previous)
    scope=book["nodes"]["S-SCOPE-"+key]
    require(not book["nodes"][key]["waiting_on"] and scope["state"]=="AUTO_ADMITTED","Missing task admission")
    base=d.RUN/"acceptance"/name
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    card=ref(d.BASE/"tasks/session_cards.json")
    files=["ops/system_purpose_restore.py"] if name=="purpose-restore" else ["ops/system_host_paths.py","tests/agent/reference_host.py","tests/agent/mcp_driver.py"]
    if name=="host-r2":
        from zipfile import ZipFile
        registry="evidence/admission/project-development/dispatch/"
        with ZipFile(d.ROOT/book["reference_candidate"]["path"]) as archive:
            link=decode(archive.read(registry+"current.json"))["dispatch"]
        require(ref(d.ROOT/registry/link["path"])["sha256"]==link["sha256"],"Legacy harness inventory changed")
        files.append(registry+link["path"])
    c=datetime.now(timezone.utc)
    plan=dict(node=key,revision=d.REVISION,candidate=book["reference_candidate"],ledger=previous,scope=scope["receipt"],
              registered_at=c.isoformat(),until=(c+timedelta(minutes=20)).isoformat(),cards=card,
              required=next(t["system_cases"] for t in read(card)["tasks"] if t["id"]==key),
              isolation="Synthetic, separate local reference processes and native storage",runner=ref(Path(__file__).resolve()),
              assets=[ref(d.ROOT/f) for f in files],stager=ref(Path(candidate_env.__file__)))
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        t=Path(gettempdir()).resolve()
        with TemporaryDirectory(prefix="e3sup-",ignore_cleanup_errors=True) as folder:
            home=Path(folder).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            for asset in plan["assets"]:
                dest=home/asset["path"]
                if not dest.exists():
                    dest.parent.mkdir(exist_ok=True,parents=True)
                    dest.write_bytes(content(asset))
                require(dest.read_bytes()==content(asset),"Staging mismatch")
            if name=="host-r2":
                commands=[[home/files[1],home/".runtime/verified",t/"eaief-dev-51fad9a6/core-pg/pgsql/bin",t/"e3q11a/dbt/python.exe",out/"native"],
                          [home/files[0],"worker",home,out]]
            else:
                commands=[[home/files[0],home,out]]
            for i,args in enumerate(commands):
                sub=subprocess.run([t/"e3q11a/service/python.exe","-I","-B","-X","utf8",*args],cwd=home,
                                   env=dict(os.environ,TEMP=str(t),TMP=str(t)),capture_output=True,timeout=600)
                atomic(out/f"step-{i}.log",sub.stdout+sub.stderr)
                require(sub.returncode==0,"Failed: "+str(out/f"step-{i}.log"))
        end.update(outcome="OBSERVED",raw=[ref(f) for f in sorted(out.rglob("*.json")) if f.name!="registration.json"])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    run(sys.argv[1])
