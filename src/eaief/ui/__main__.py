"""Local UI, API and CLI use the same authenticated domain commands."""
import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
import webbrowser

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.reference.session_store import decode


def http(port,token,path,body=None):
    if type(port) is not int or not 0<port<=65535:raise ValueError("Expected a local port")
    with closing(HTTPConnection("127.0.0.1",port,timeout=120)) as c:
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}
        if body is None:c.request("GET",path,headers=headers)
        else:c.request("POST",path,json.dumps(body,ensure_ascii=False).encode(),headers)
        reply=c.getresponse()
        return reply.status,reply.read(),reply.getheader("Content-Type")


def main():
    parser=argparse.ArgumentParser(description="EAIEF Product Workspace")
    sub=parser.add_subparsers(dest="op",required=True)
    server=sub.add_parser("serve")
    server.add_argument("--inputs",type=Path,required=True)
    server.add_argument("--pg-bin",type=Path,required=True)
    server.add_argument("--session-file",type=Path,required=True)
    for key in ("query-python","dbt-python","validator-python","packages","schemas"):
        server.add_argument("--"+key,type=Path)
    server.add_argument("--port",type=int,default=0)
    for name in ("query","action","open"):
        cmd=sub.add_parser(name)
        cmd.add_argument("--port",type=int)
        cmd.add_argument("--session-file",type=Path)
        cmd.add_argument("--actor")
        cmd.add_argument("--view",required=name!="open")
        if name=="query":
            cmd.add_argument("--q",default="");cmd.add_argument("--cursor",default="");cmd.add_argument("--limit",type=int,default=30)
            cmd.add_argument("--format",choices=["json","csv"],default="json")
            cmd.add_argument("--events-after",type=int)
        if name=="action":cmd.add_argument("--request",type=Path,required=True)
    args=parser.parse_args()
    if args.op=="serve":
        from eaief.ui.demo import launch
        launch(args)
        return
    if args.session_file:
        session=decode(args.session_file.read_bytes());port=session["port"]
        token=session["actors"][args.actor or session["default"]]
    else:
        port=args.port;token=os.environ.get("EAIEF_WORKSPACE_SESSION","")
    if not token:parser.error("A registered local session is required")
    if args.op=="open":
        code,raw,_=http(port,token,"/api/workspace-ticket",{})
        if code!=200:raise ValueError("Access ticket unavailable")
        view=args.view or ""
        webbrowser.open(f"http://127.0.0.1:{port}/workspace/{view}#ticket="+json.loads(raw)["ticket"])
        return
    path="/api/views/"+args.view
    if args.op=="query":
        params={"q":args.q,"limit":args.limit,"cursor":args.cursor,"format":args.format}
        if args.events_after is not None:params={"events_after":args.events_after}
        code,raw,ct=http(port,token,path+"?"+urlencode(params))
    else:code,raw,ct=http(port,token,path,json.loads(args.request.read_bytes()))
    if ct.startswith("text/csv"):sys.stdout.buffer.write(raw)
    else:sys.stdout.buffer.write((json.dumps({"status":code,"body":json.loads(raw)},ensure_ascii=False)+"\n").encode("utf8"))


if __name__=="__main__":main()
