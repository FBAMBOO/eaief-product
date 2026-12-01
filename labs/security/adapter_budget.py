"""Probe projection budgets and resumed policy epochs over real SDK and MCP transports."""
import asyncio
from contextlib import closing, contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading


@contextmanager
def serve(handler):
    with HTTPServer(("127.0.0.1",0), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


async def trial(e1, out):
    sys.path.insert(0,str(e1/"labs/integration"))
    from p11 import adapter
    from common import Recorder
    from agent_client import WIRE
    out.mkdir(parents=True, exist_ok=False)
    rec = Recorder(out)
    received, grants = [], []
    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def result(self,status,value):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())
        def body(self):
            return json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    class Sink(Endpoint):
        def do_POST(self):
            received.append(self.body())
            self.result(200, {"observed":len(received)})
    with serve(Sink) as target:
        for name in ("http-sdk","mcp-stdio"):
            policy = dict(epoch=4, account="sim:requester", remaining=1)
            class Core(Endpoint):
                def do_POST(self):
                    raw=self.body()
                    code, label = 403, "denied"
                    if (self.path=="/v2/tasks/local/context-projections" and self.headers["EAIEF-Contract"]==WIRE
                        and self.headers["Authorization"]=="Bearer "+policy["account"]
                        and raw=={"fields":["public"],"tenant":"sim","epoch":policy["epoch"]}):
                        if policy["remaining"]==0:
                            code, label = 429, "budget"
                        else:
                            policy["remaining"]-=1
                            with closing(http.client.HTTPConnection("127.0.0.1",target,timeout=3)) as sink:
                                sink.request("POST","/receive",json.dumps(dict(value=42,epoch=policy["epoch"])))
                                assert sink.getresponse().status==200
                            code, label = 202, "observed"
                    self.result(code,{"status":label})
            with serve(Core) as port:
                async def call(send,label,expected,**changes):
                    body={"fields":["public"],"tenant":"sim","epoch":4,**changes}
                    reply=await send(dict(operation="project_context",body=body,revision=1,key=label,wire=WIRE))
                    rec.check(label,expected,reply["status"],transport=name,body=body,reply=reply,wire_count=len(received))
                async with adapter(name,port,rec) as (send,_):
                    await call(send,"unprojected body",403,fields=["public","private"])
                    await call(send,"other tenant",403,tenant="other")
                    await call(send,"allowed projection",202)
                    await call(send,"over budget",429)
                policy.update(epoch=5,remaining=1,account="sim:second")
                async with adapter(name,port,rec) as (send,_):
                    await call(send,"resumed old grant",403)
                    await call(send,"resumed switched account",403,epoch=5)
                grants.append(dict(host="local-synthetic",adapter=name,version=WIRE,account="sim:requester",
                                   tool="project_context",policy_epochs=[4,5],level="C1",model=None,provider_usage=None,
                                   source="results.jsonl",full_external_pep=False))
    rec.check("independent sink projections",[{"value":42,"epoch":4}]*2,received)
    (out/"qualification.json").write_text(json.dumps(grants,indent=2),encoding="utf8")
    (out/"receiver.json").write_text(json.dumps(received,indent=2),encoding="utf8")
    rec.finish()


if __name__=="__main__":
    asyncio.run(trial(*(Path(s).resolve() for s in sys.argv[1:])))
