"""Start the isolated example or inspect an existing authenticated local host."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from adapters.agent.reference.sdk import HostClient
from adapters.agent.reference.session_store import encode,decode


def main():
    cli=argparse.ArgumentParser(description="EAIEF Controlled Host")
    subs=cli.add_subparsers(dest="command",required=True)
    start=subs.add_parser("serve",help="Start the actual isolation demonstration service")
    start.add_argument("--inputs",type=Path,required=True)
    start.add_argument("--pg-bin",type=Path,required=True)
    start.add_argument("--port",type=int,default=0)
    start.add_argument("--session-file",type=Path,required=True,help="One-time machine document, first created, removed after exit")
    for op in ("capabilities","invoke"):
        tool=subs.add_parser(op)
        tool.add_argument("--session-file",type=Path,required=True)
        if op=="invoke":
            tool.add_argument("operation")
            tool.add_argument("--arguments",required=True,help="JSON object")
    args=cli.parse_args()
    if args.command!="serve":
        binding=decode(args.session_file.read_bytes())
        sdk=HostClient(binding["port"],binding["token"])
        ret=sdk.request() if args.command=="capabilities" else sdk.request(args.operation,json.loads(args.arguments))
        print(json.dumps(ret,ensure_ascii=False))
        return
    if args.session_file.exists():cli.error("Session file already exists")
    if not 0<=args.port<=65535:cli.error("Invalid loopback port")
    with TemporaryDirectory(prefix="eaief-reference-",ignore_cleanup_errors=True) as tmp,demo(args.inputs.resolve(),args.pg_bin.resolve(),Path(tmp)) as d,serve(d["host"],args.port) as endpoint:
        fd=os.open(args.session_file,os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(encode({"port":endpoint["port"],"token":d["tokens"]["agent-one"]}))
            print("EAIEF Host 127.0.0.1:"+str(endpoint["port"]),flush=True)
            try:Event().wait()
            except KeyboardInterrupt:pass
        finally:args.session_file.unlink(missing_ok=True)


if __name__=="__main__":main()
