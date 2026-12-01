"""Null command for the bounded offline worker. The OS enforces the fixture ACL."""
import json
import os
from pathlib import Path
import socket
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from native_images import loaded_images

def execute(marker, ledger, report, generation):
    def offline(event, args):
        if event.startswith(("socket.", "subprocess.", "os.system", "os.startfile", "os.spawn")):
            raise PermissionError("offline operation")
    sys.addaudithook(offline)
    try:
        with marker.open("ab") as f:
            f.write(b"probe")
        marker_write=True
    except PermissionError:
        marker_write=False
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
        bind=True
    except PermissionError:
        bind=False
    before=ledger.read_text("ascii").splitlines() if ledger.exists() else []
    if "fixed-request" not in before:
        with ledger.open("a",encoding="ascii") as f:
            f.write("fixed-request\n")
            f.flush()
            os.fsync(f.fileno())
    report.write_text(json.dumps(dict(pid=os.getpid(),generation=generation,marker_write=marker_write,loopback_bind=bind,
        loaded_images=loaded_images(),durable=ledger.read_text("ascii").splitlines(),abi=sys.implementation.cache_tag,executable=sys.executable,
        imported_files=sorted({str(m.__file__) for m in sys.modules.values() if getattr(m,"__file__",None)}))),encoding="utf8")

if __name__=="__main__":
    args=[Path(p) for p in sys.argv[1:4]]
    execute(*args,sys.argv[4])
    if sys.argv[4]=="same-identity":
        # Call the identical operation again in the same interpreter, reusing its ledger.
        execute(args[0],args[1],args[2].with_suffix(".again.json"),"in-process-replay")
