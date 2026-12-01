"""Keep the original alarm and verify which loopback job actually consumes the flagged PostgreSQL cluster."""
import os
from pathlib import Path
import sys
from tempfile import gettempdir
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths
def run():
    release,pkg=paths("024");prior=release/"installation/024/isolated";before=read(prior/"before-close.json")
    flagged=next(r for r in before["processes"] if r["pid"]==34264)
    seen=dict(registered_at=now(),candidate=ref(pkg),observed=flagged,launcher_parent=before["parent"],owned_clusters=before["clusters"],clients=[])
    try:
        pg=psutil.Process(flagged["pid"]);assert abs(pg.create_time()-flagged["birth"])<.01
        folder=next(Path(a).resolve() for a in pg.cmdline() if "eaief-f2-pg-" in a.lower() and a.lower().endswith("data"))
        assert folder.is_relative_to(Path(gettempdir()).resolve()) and folder not in [Path(c["path"]).resolve() for c in before["clusters"]]
        port=int((folder/"postmaster.pid").read_text("utf8").splitlines()[3])
        seen.update(flagged_cluster=str(folder),flagged_port=port)
        for c in psutil.net_connections("tcp"):
            if c.raddr and c.raddr.port==port and c.pid:
                owner=psutil.Process(c.pid)
                seen["clients"].append(dict(pid=c.pid,name=owner.name(),birth=owner.create_time(),state=c.status,native_runner=[Path(s).name for s in owner.cmdline() if s.lower().endswith(".py")]))
    except psutil.NoSuchProcess:seen["flagged_retired_before_second_sample"]=True
    seen["prior"]=[ref(p) for p in sorted(prior.iterdir()) if p.is_file()]
    seen["first_result"]="Original strict observer failed with this additional PostgreSQL process tree outside its captured private cluster set; the independent live operating-system sample identifies the loopback consumer. The original failure is retained."
    save(release/"installation/ownership.json",seen)
    sys.path.insert(0,str(ROOT/"tests/reference_revision"))
    import launcher_shutdown as launcher
    class Files:
        def __truediv__(self,name):return {"launcher-shutdown-regression":release/"installation","reference-product-012":pkg.parent}[name]
    launcher.RUN=Files();os.environ["EAIEF_LAUNCH_RESULT_GROUP"]="024-r2";launcher.run("024","isolated")
if __name__=="__main__":run()

