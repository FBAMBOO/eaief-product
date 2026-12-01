"""Measure sealed release 018 using the frozen four-profile workload and deployment lifecycle."""
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,now,read,ref,save
from system_trace_release import paths
import system_operations_retest as reference

BASE18,PKG=paths("018")
ops=reference.trial
ops.OUT=BASE18/"operations"
ops.ZIP=PKG
ops.SCRIPT=Path(__file__).resolve()
reference.VERSION="018"


def lifecycle():
    out=BASE18/"lifecycle"
    spec=BASE18/"lifecycle-protocol.json"
    harness=ROOT/"tests/deploy/lifecycle.py";before=BASE/"release-016/r2/lifecycle/manifest.json"
    save(spec,dict(candidate=ref(PKG),registered_at=now(),expected=ref(before),driver=ref(Path(__file__).resolve()),
        test=ref(harness),scope="Four unchanged deployment modes and all original native lifecycle cases on 018"))
    start=now()
    with TemporaryDirectory(prefix="l018-") as t,ZipFile(PKG) as z:
        home=Path(t)
        for name in ("manager.py","profiles.json","schema.sql"):(home/name).write_bytes(z.read("ops/deploy/"+name))
        sys.path.insert(0,str(home))
        runpy.run_path(str(harness))["run"](ROOT/".runtime/verified",out)
    save(BASE18/"lifecycle-execution.json",dict(candidate=ref(PKG),registration=ref(spec),started_at=start,ended_at=now(),
        raw=[ref(f) for f in sorted(out.rglob("*")) if f.is_file()]))


if __name__=="__main__":
    action=sys.argv[1]
    if action=="freeze":
        ops.OUT.mkdir()
        ops.save(ops.OUT/"protocol.json",ops.protocol())
    elif action=="run":ops.execute()
    elif action=="lifecycle":lifecycle()
    elif action=="worker":
        phase,mode,work,dest,port=sys.argv[2:];ops.worker(phase,mode,Path(work),Path(dest),int(port))
    else:raise ValueError(action)

