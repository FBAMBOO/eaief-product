"""Bind a live loopback-only native peer to the immutable 036/7B qualification subject."""
from pathlib import Path
import sys
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parent))
from study_order_capability_040 import AREA,ASSET,cap,checked,immutable,read,ref

def observe(stage):
    assert stage in ("development","gate")
    folder=AREA/stage;registration=AREA/"registration.json" if stage=="development" else folder/"registration.json"
    dest=folder/"operating-system-receiver.json"
    if dest.exists():return ref(dest)
    subject=read(ASSET)
    weight=Path(read(checked(subject["source"]))["cached"])
    matches=[]
    for proc in psutil.process_iter(["name"]):
        if proc.info["name"]!="llama-server.exe":continue
        try:argv=proc.cmdline()
        except (psutil.AccessDenied,psutil.NoSuchProcess):continue
        if "-m" not in argv or not Path(argv[argv.index("-m")+1]).samefile(weight):continue
        flags={k:argv[argv.index(k)+1] for k in ("--host","--port","-np","-c","-t","-tb")}
        listeners=[(c.laddr.ip,c.laddr.port) for c in proc.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
        assert flags["--host"]=="127.0.0.1" and listeners==[("127.0.0.1",int(flags["--port"]))]
        assert (flags["-np"],flags["-c"],flags["-t"],flags["-tb"])==("1","1025","8","8")
        matches.append(dict(pid=proc.pid,parent=proc.ppid(),birth=proc.create_time(),actual_model=str(weight),flags=flags,listeners=listeners,rss=proc.memory_info().rss))
    assert len(matches)==1
    return immutable(dest,dict(program=ref(Path(__file__).resolve()),registration=ref(registration),subject=ref(ASSET),at=cap.trial.stamp(),receiver=matches[0]))

if __name__=="__main__":print(observe(sys.argv[1]))
