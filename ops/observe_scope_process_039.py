"""Observe the one local 039 receiver and its registered CPU and token limits."""
from pathlib import Path
import sys
import psutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import WEIGHT,trial
from verify_system_reuse import ref
from verify_system_root_causes_025 import immutable


def capture(stage):
    assert stage in ("evidence-scope","gate")
    area=trial.BASE/"remediation-039"/stage
    output=area/"operating-system-receiver.json"
    if output.exists():return ref(output)
    matches=[]
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").casefold()!="llama-server.exe":continue
        try:args=p.cmdline()
        except(psutil.NoSuchProcess,psutil.AccessDenied):continue
        if "-m" not in args or not Path(args[args.index("-m")+1]).samefile(WEIGHT):continue
        names=("--host","--port","-t","-tb","-np","-c")
        switches={k:args[args.index(k)+1] for k in names}
        assert [switches[k] for k in ("--host","-t","-tb","-np","-c")]==["127.0.0.1","8","8","1","1025"]
        listeners=[(c.laddr.ip,c.laddr.port) for c in p.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
        assert listeners==[("127.0.0.1",int(switches["--port"]))]
        matches.append(dict(pid=p.pid,parent=p.ppid(),started=p.create_time(),rss=p.memory_info().rss,
                            model=str(WEIGHT),flags=switches,listeners=listeners))
    assert len(matches)==1
    return immutable(output,dict(captured=trial.stamp(),program=ref(Path(__file__).resolve()),registration=ref(area/"registration.json"),receiver=matches[0]))


if __name__=="__main__":print(capture(sys.argv[1]))
