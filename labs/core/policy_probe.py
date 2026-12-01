"""Compare the local policy predicates on identical cases and inspect mTLS delivery at the receiver."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import sys
import tempfile
from threading import Thread
from time import perf_counter_ns
import cedarpy

inp,out=(Path(s).resolve() for s in sys.argv[1:])
out.mkdir(parents=True,exist_ok=False)
sys.path.insert(0,str(inp/"E3/integration"))
from sim_certs import issue

policy_text=(inp/"E1/labs/service/code/policy.cedar").read_text()
policy=cedarpy.PolicySet.from_str(policy_text)
cases=[
    ("current",dict(actor_tenant="A",resource_tenant="A",purpose="analysis",available=True),True),
    ("wrong-tenant",dict(actor_tenant="B",resource_tenant="A",purpose="analysis",available=True),False),
    ("wrong-purpose",dict(actor_tenant="A",resource_tenant="A",purpose="other",available=True),False),
    ("unavailable",dict(actor_tenant="A",resource_tenant="A",purpose="analysis",available=False),False),
    ("missing-tenant",dict(actor_tenant="A",purpose="analysis",available=True),False),
    ("unknown-availability",dict(actor_tenant="B",resource_tenant="B",purpose="analysis"),False)]
def decide(q,mode):
    if mode=="minimal":
        return (set(q)=={"actor_tenant","resource_tenant","purpose","available"} and q["available"] is True
                and q["purpose"]=="analysis" and q["actor_tenant"]==q["resource_tenant"])
    req={"principal":'User::"fixture"',"action":'Action::"admit"',"resource":'Resource::"fixture"',"context":q}
    result=cedarpy.is_authorized(req,policy,[])
    return result.decision==cedarpy.Decision.Allow and not result.diagnostics.errors
with gzip.open(out/"policy-raw.jsonl.gz","wt") as log:
    summaries=[]
    for width in (1,10,50):
        for mode in ("minimal","cedar"):
            def measure(i):
                name,q,want=cases[i%len(cases)]
                t=perf_counter_ns();got=decide(q,mode);ms=(perf_counter_ns()-t)/1e6
                return dict(seq=i,case=name,mode=mode,width=width,expected=want,actual=got,input=q,ms=ms)
            with ThreadPoolExecutor(width) as pool: rows=list(pool.map(measure,range(600)))
            for r in rows:log.write(json.dumps(r)+"\n")
            p95=sorted(r["ms"] for r in rows)[569]
            bad=sum(r["actual"]!=r["expected"] for r in rows)
            summaries.append(dict(mode=mode,width=width,n=600,errors=bad,p95_ms=p95))
            assert bad==0
wire=[];checks=[]
class Receiver(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        b=self.rfile.read(int(self.headers["content-length"]))
        wire.append(dict(payload=b.hex(),digest=hashlib.sha256(b).hexdigest(),client_authenticated=bool(self.connection.getpeercert())))
        self.send_response(200);self.send_header("Content-Length","0");self.end_headers()
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);local=root/"trusted";foreign=root/"foreign"
    local.mkdir();foreign.mkdir();issue(local);issue(foreign)
    srv=ThreadingHTTPServer(("127.0.0.1",0),Receiver)
    cx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);cx.load_cert_chain(local/"server.pem",local/"server.key")
    cx.load_verify_locations(local/"ca.pem");cx.verify_mode=ssl.CERT_REQUIRED;cx.verify_flags|=ssl.VERIFY_X509_STRICT
    srv.socket=cx.wrap_socket(srv.socket,server_side=True)
    thread=Thread(target=srv.serve_forever);thread.start()
    try:
        for name,cr,ca,expected in [("trusted",local,local,200),("missing",None,local,None),("untrusted-client",foreign,local,None),("untrusted-server",local,foreign,None)]:
            client=ssl.create_default_context(cafile=str(ca/"ca.pem"));client.verify_flags|=ssl.VERIFY_X509_STRICT
            if cr:client.load_cert_chain(cr/"client.pem",cr/"client.key")
            count=len(wire)
            with closing(http.client.HTTPSConnection("127.0.0.1",srv.server_port,context=client,timeout=4)) as conn:
                try:
                    conn.request("POST","/receipt",name.encode())
                    resp=conn.getresponse();actual=resp.status;resp.read();error=None
                except (OSError,http.client.HTTPException) as exc:actual=None;error=type(exc).__name__
            checks.append(dict(case=name,expected=expected,status=actual,exception=error,delivered=len(wire)-count))
            assert actual==expected and len(wire)-count==(1 if expected else 0)
    finally:srv.shutdown();srv.server_close();thread.join()
(out/"summary.json").write_text(json.dumps(dict(policy=summaries,policy_sha256=hashlib.sha256(policy_text.encode()).hexdigest(),
    transport=checks,wire=wire,openssl=ssl.OPENSSL_VERSION,comparison_scope="In-process policy decision time only; full PG enforcement and transaction evidence is separate."),indent=2),"utf8")
