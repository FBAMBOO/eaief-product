"""The registered loopback Core transport. A separately provisioned bridge identifies genuine MCP calls."""
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hmac
import json
import secrets
from threading import Thread
from urllib.parse import urlsplit


def unique(pairs):
    value=dict(pairs)
    if len(value)!=len(pairs):raise ValueError("Duplicate JSON member")
    return value


@contextmanager
def serve(host,port=0,*,workspace=None):
    bridge=secrets.token_urlsafe(32)
    traces=[]
    class Api(BaseHTTPRequestHandler):
        def _send(self,status,data,ct="application/json; charset=utf-8"):
            raw=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",ct)
            self.send_header("Content-Length",str(len(raw)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers()
            self.wfile.write(raw)
        def _request(self):
            path=urlsplit(self.path).path
            transport="mcp" if hmac.compare_digest(self.headers.get("X-EAIEF-Bridge",""),bridge) else "http"
            trace={"method":self.command,"path":path if path in ("/v1/call","/v1/capabilities") else "/workspace","transport":transport}
            try:
                if workspace is not None and not path.startswith("/v1/"):
                    status,data,ct=workspace.handle(self,host)
                else:
                    if self.headers.get("EAIEF-Reference")!="1":raise ValueError("Unsupported reference version")
                    auth=self.headers.get("Authorization","")
                    if not auth.startswith("Bearer "):raise PermissionError("No current session")
                    token=auth[7:]
                    ct="application/json; charset=utf-8"
                    if self.command=="GET" and path=="/v1/capabilities":
                        status,data=200,host.capabilities(token,transport)
                    elif self.command=="POST" and path=="/v1/call":
                        size=int(self.headers.get("Content-Length","0"))
                        if not 0<size<=32768:raise ValueError("Invalid request length")
                        obj=json.loads(self.rfile.read(size),object_pairs_hook=unique)
                        if not isinstance(obj,dict) or set(obj)!={"operation","arguments"}:raise ValueError("Invalid request envelope")
                        result=host.call(token,obj["operation"],obj["arguments"],transport=transport)
                        status,data=200,result
                        if result["status"] in ("audit_unavailable","unknown_effect"):status=503
                        elif result["status"] not in ("observed","sent"):status=409
                    else:
                        status,data=404,{"status":"unavailable"}
            except PermissionError:
                status,data,ct=403,{"status":"denied"},"application/json"
            except (ValueError,TypeError,KeyError,UnicodeError):
                status,data,ct=400,{"status":"invalid"},"application/json"
            except Exception:
                status,data,ct=503,{"status":"unavailable"},"application/json"
            traces.append(dict(trace,status=status))
            self._send(status,data,ct)
        do_POST=_request
        do_GET=_request
        def log_message(self,*args):pass
    with ThreadingHTTPServer(("127.0.0.1",port),Api) as server:
        worker=Thread(target=server.serve_forever)
        worker.start()
        try:yield dict(port=server.server_port,bridge=bridge,trace=traces)
        finally:
            server.shutdown()
            worker.join()
