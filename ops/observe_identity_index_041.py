"""Observe the receiver for the 041 known-identity run independently of the product."""
from pathlib import Path
import sys
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

area=OUT.parent/"remediation-041/identity-regression"
path=area/"operating-system-receiver.json"
if not path.exists():
    start=ref(area/"start.json");reg=read(checked(read(checked(start))["registration"]))
    target=Path(read(checked(read(checked(reg["descriptor"]))["source"]))["cached"])
    assert not (area/"end.json").exists()
    observed=[]
    for proc in psutil.process_iter(["name"]):
        if proc.info["name"]!="llama-server.exe":continue
        args=proc.cmdline()
        assert Path(args[args.index("-m")+1]).samefile(target)
        flags={k:args[args.index(k)+1] for k in ("--host","--port","-c","-t","-tb","-np")}
        ports=[(c.laddr.ip,c.laddr.port) for c in proc.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN]
        assert ports==[("127.0.0.1",int(flags["--port"]))] and flags["--host"]=="127.0.0.1"
        assert tuple(flags[k] for k in ("-c","-t","-tb","-np"))==("1025","8","8","1")
        observed.append(dict(pid=proc.pid,parent=proc.ppid(),flags=flags,listeners=ports,model=str(target)))
    assert len(observed)==1
    immutable(path,dict(program=ref(Path(__file__).resolve()),start=start,at=now(),subject=reg["descriptor"],receiver=observed[0]))
print(ref(path))
