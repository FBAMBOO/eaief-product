"""Four local entry paths to one authorized operation router. Session credentials stay out of the durable queue."""
from contextlib import closing,contextmanager
from hashlib import sha256
import hmac
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import secrets
import sqlite3
from threading import Thread
import time


def invoke(port,token,mode,operation,arguments,*,bridge=""):
    raw=json.dumps(dict(mode=mode,operation=operation,arguments=arguments)).encode()
    with closing(HTTPConnection("127.0.0.1",port,timeout=90)) as c:
        c.request("POST","/mode/call",raw,{"Authorization":"Bearer "+token,"Content-Type":"application/json","EAIEF-Mode-Bridge":bridge})
        response=c.getresponse();result=json.loads(response.read())
        if response.status==403:raise PermissionError("Registered operation denied")
        if response.status!=200:raise ValueError("Invalid routed operation")
        return result


@contextmanager
def http_server(handler):
    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            status=200
            try:
                n=int(self.headers.get("Content-Length","0"));auth=self.headers.get("Authorization","")
                if self.path!="/mode/call" or not auth.startswith("Bearer "):raise PermissionError()
                if not 0<n<=8192:raise ValueError()
                def unique(pairs):
                    v=dict(pairs)
                    if len(v)!=len(pairs):raise ValueError()
                    return v
                msg=json.loads(self.rfile.read(n),object_pairs_hook=unique)
                if set(msg)!={"mode","operation","arguments"}:raise ValueError()
                result=handler(auth[7:],msg,self.headers.get("EAIEF-Mode-Bridge",""))
            except PermissionError:status,result=403,{"status":"denied"}
            except (ValueError,TypeError,KeyError):status,result=400,{"status":"invalid"}
            body=json.dumps(result).encode()
            self.send_response(status);self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    with ThreadingHTTPServer(("127.0.0.1",0),Server) as service:
        thread=Thread(target=service.serve_forever);thread.start()
        try:yield service.server_port
        finally:service.shutdown();thread.join()


@contextmanager
def network(router):
    secret=secrets.token_urlsafe(32)
    def serve(token,msg,bridge):
        if bridge and not hmac.compare_digest(bridge,secret):raise PermissionError()
        return router.call(token,"gateway" if bridge else "service",msg["mode"],msg["operation"],msg["arguments"])
    with http_server(serve) as service:
        def forward(token,msg,bridge):
            if bridge:raise PermissionError()
            return invoke(service,token,msg["mode"],msg["operation"],msg["arguments"],bridge=secret)
        with http_server(forward) as gateway:
            yield {"service":service,"gateway":gateway}


class WorkQueue:
    def __init__(self,path,router,resolve_token):
        self.path,self.router,self.resolve=path,router,resolve_token
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS host_jobs(ticket TEXT PRIMARY KEY,credential TEXT,mode TEXT,operation TEXT,
                        args BLOB,state TEXT,result BLOB,at REAL)""")

    def enqueue(self,token,mode,operation,args):
        self.router._identity(token)
        key=secrets.token_hex(16);identity=sha256(token.encode()).hexdigest()
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("INSERT INTO host_jobs VALUES(?,?,?,?,?,'queued',NULL,?)",(key,identity,mode,operation,json.dumps(args),time.time()))
        return key

    def work(self,ticket):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT credential,mode,operation,args,state FROM host_jobs WHERE ticket=?",(ticket,)).fetchone()
            if not row or row[4]!="queued":return
            db.execute("UPDATE host_jobs SET state='running' WHERE ticket=?",(ticket,))
        token=self.resolve(row[0])
        try:
            if not token or sha256(token.encode()).hexdigest()!=row[0]:raise PermissionError()
            result=self.router.call(token,"orchestration",row[1],row[2],json.loads(row[3]));state="completed"
        except (PermissionError,ValueError):
            state,result="denied",None
        except OSError:
            state,result="unknown_effect",None
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("UPDATE host_jobs SET state=?,result=? WHERE ticket=? AND state='running'",(state,json.dumps(result),ticket))

    def result(self,token,ticket):
        self.router._identity(token)
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute("SELECT state,result,mode,operation,args FROM host_jobs WHERE ticket=? AND credential=?",
                           (ticket,sha256(token.encode()).hexdigest())).fetchone()
        if not row or row[0]=="denied":raise PermissionError("No eligible result")
        result=json.loads(row[1]) if row[0]=="completed" else None
        if row[3]!="probe":
            self.router.check_queue_read(token,row[2],row[3],json.loads(row[4]),result)
        elif row[0]=="completed":
            return self.router.call(token,"orchestration",row[2],"probe",json.loads(row[4]))
        return {"state":row[0]} if result is None else result

