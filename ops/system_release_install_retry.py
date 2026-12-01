"""Retain initial shutdown observations and replay the original, unchanged isolated launcher probe."""
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,save,ref,read,now
from system_trace_release import paths

def run():
    out,pkg=paths("020")
    failed=out/"installation/020/isolated"
    source=ROOT/"tests/reference_revision/launcher_shutdown.py"
    assert read(failed/"installation.json")["candidate_sha256"]==ref(pkg)["sha256"]
    assert not (failed/"complete.json").exists()
    save(out/"installation/initial-failure.json",dict(registered_at=now(),candidate=ref(pkg),mode="isolated",
        reason="Final live-child assertion observed 10 PostgreSQL processes. The recorded close already showed successful worker, supervisor and shell exit. Later the root 31556 was retired. The original close does not pass.",
        observer=ref(source),raw=[ref(k) for k in sorted(failed.glob("*")) if k.is_file()],retry="Fresh installation and full original strict runtime assertions on the same package."))
    sys.path.insert(0,str(source.parent))
    import launcher_shutdown as launcher
    class Files:
        def __truediv__(self,name):
            return {"launcher-shutdown-regression":out/"installation","reference-product-012":pkg.parent}[name]
    launcher.RUN=Files()
    os.environ["EAIEF_LAUNCH_RESULT_GROUP"]="020-r2"
    launcher.run("020","isolated")
if __name__=="__main__":run()

