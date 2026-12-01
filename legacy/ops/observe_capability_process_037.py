"""Capture non-secret server resource switches and loopback listener for the registered 7B process."""
from pathlib import Path
import sys

import psutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_supply_037 import AREA,WEIGHT,trial
from verify_system_reuse import ref,read
from verify_system_root_causes_025 import immutable


def capture():
    target=AREA/"gate/resource-observation.json"
    if target.exists():return ref(target)
    descriptor=ref(AREA/"trial-weight-registration.json")
    selected=[]
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower()!="llama-server.exe":continue
        try:args=p.cmdline()
        except (psutil.NoSuchProcess,psutil.AccessDenied):continue
        if "-m" not in args or not Path(args[args.index("-m")+1]).samefile(WEIGHT):continue
        flags={s:args[args.index(s)+1] for s in ("--host","--port","-t","-tb","-c","-np")}
        listeners=[dict(host=c.laddr.ip,port=c.laddr.port) for c in p.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
        assert flags["--host"]=="127.0.0.1" and listeners==[dict(host="127.0.0.1",port=int(flags["--port"]))]
        assert int(flags["-t"])==int(flags["-tb"])==read(AREA/"trial-weight-registration.json")["cpu_threads"]==8
        assert (flags["-c"],flags["-np"])==("1025","1")
        selected.append(dict(pid=p.pid,parent_pid=p.ppid(),creation_epoch=p.create_time(),rss=p.memory_info().rss,
            executable=Path(args[0]).name,weight_path=str(WEIGHT),flags=flags,listeners=listeners))
    assert len(selected)==1, "Expected exactly one active 7B receiver"
    return immutable(target,dict(captured_at=trial.stamp(),program=ref(Path(__file__).resolve()),descriptor=descriptor,
        original_registration=ref(AREA/"gate/registration.json"),observed=selected[0],
        scope="Operating-system sample during the original gate. Records only the allowlisted resource switches and real listening socket."))


if __name__=="__main__":print(capture())
