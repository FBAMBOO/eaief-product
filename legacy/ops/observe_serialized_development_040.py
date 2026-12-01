"""Record the sole active OS receiver for the independently enrolled new-industry panel."""
from pathlib import Path
import sys
import psutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
from seal_serialized_development_040 import AREA
from verify_system_policy_seal import now
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def observe():
    dest=AREA/"operating-system-receiver.json"
    if dest.exists():return ref(dest)
    assert not (AREA/"end.json").exists()
    start=ref(AREA/"start.json");registration=read(checked(read(checked(start))["protocol"]))
    subject=read(checked(registration["subject"]));w=Path(read(checked(subject["source"]))["cached"])
    matches=[]
    for proc in psutil.process_iter(["name"]):
        if proc.info["name"]!="llama-server.exe":continue
        args=proc.cmdline()
        assert Path(args[args.index("-m")+1]).samefile(w)
        flags={k:args[args.index(k)+1] for k in ("--host","--port","-np","-c","-t","-tb")}
        listening=[(c.laddr.ip,c.laddr.port) for c in proc.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
        assert flags["--host"]=="127.0.0.1" and listening==[("127.0.0.1",int(flags["--port"]))]
        assert (flags["-np"],flags["-c"],flags["-t"],flags["-tb"])==("1","1025","8","8")
        matches.append(dict(pid=proc.pid,ppid=proc.ppid(),birth=proc.create_time(),flags=flags,actual_model=str(w),listeners=listening))
    assert len(matches)==1
    return immutable(dest,dict(program=ref(Path(__file__).resolve()),observed=now(),start=start,subject=registration["subject"],receiver=matches[0]))


if __name__=="__main__":print(observe())
