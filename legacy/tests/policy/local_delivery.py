"""Run the restricted product path against two tenant roles, a real R3 worker and an mTLS receiver."""
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.api.r3 import LocalOperations
from eaief.api.r3_service import open_authority, gateway
from eaief.policy.local import GrantRequest, LocalDelivery


class Quiet(WSGIRequestHandler):
    def log_message(self,*args):
        pass


def serve(stack, server):
    stack.enter_context(server)
    thread = Thread(target=server.serve_forever)
    thread.start()
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return server.server_port


def run(inputs, image, service_runtime, pg_bins, out):
    sys.path[:0] = [str(inputs/"E1/labs/service/code"),str(inputs/"E3/integration")]
    from pg_local import isolated_pg
    from sim_certs import issue
    os.environ["PATH"] = str(pg_bins)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    rows, received, sessions = [], [], {}
    def check(case,actual,expected):
        rows.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            raise AssertionError((case,actual,expected))
    try:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(TemporaryDirectory()))
            issue(tmp)
            mutual = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            mutual.load_cert_chain(tmp/"server.pem",tmp/"server.key")
            mutual.load_verify_locations(tmp/"ca.pem")
            mutual.verify_mode = ssl.CERT_REQUIRED
            peer = ssl.create_default_context(cafile=tmp/"ca.pem")
            peer.load_cert_chain(tmp/"client.pem",tmp/"client.key")
            class Sink(BaseHTTPRequestHandler):
                def do_POST(self):
                    payload=self.rfile.read(int(self.headers["content-length"]))
                    rec=json.loads(payload)
                    received.append(dict(packet=rec,mtls=bool(self.connection.getpeercert()),path=self.path))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"unknown" if rec["delivery_id"]=="lost-receipt" else sha256(payload).hexdigest().encode())
                def log_message(self,*args):
                    pass
            sink=HTTPServer(("127.0.0.1",0),Sink)
            sink.socket=mutual.wrap_socket(sink.socket,server_side=True)
            delivery_port=serve(stack,sink)
            contract=inputs/"F11/contracts"
            command=json.loads((contract/"examples.v2.json").read_bytes())["Cmd_create_task"]
            grantfile=tmp/"authority.json"
            for key in ("a","b"):
                sessions["sim:"+key]=dict(tenant=key,principal="reader-"+key,role="requester",read_operation=True,create_scopes=[command["scope"]])
            grantfile.write_text(json.dumps(dict(environment="SIM",sessions=sessions)),encoding="utf8")
            _, exchange=stack.enter_context(open_authority(image,service_runtime,contract,grantfile,tmp/"r3.sqlite"))
            r3port=serve(stack,make_server("127.0.0.1",0,gateway(exchange),handler_class=Quiet))
            connect=stack.enter_context(isolated_pg(pg_bins))
            ctrl=stack.enter_context(connect())
            ctrl.execute((ROOT/"src/eaief/policy/schema.sql").read_text(encoding="utf8"))
            ports={}
            requests={}
            for tenant,value in [("a",42),("b",93)]:
                role="sim_"+tenant
                actor="reader-"+tenant
                password=secrets.token_urlsafe(24)
                ctrl.execute(sql.SQL("create role {} login nosuperuser nobypassrls password {}").format(sql.Identifier(role),sql.Literal(password)))
                ctrl.execute("insert into pep_tenant_role values(%s,%s)",(role,tenant))
                ctrl.execute("insert into pep_source values(%s,'row-7',1,%s,'synthetic-private')",(tenant,value))
                for stage in ("source","egress"):
                    ctrl.execute("insert into pep_grant values(%s,%s,%s,'summary','row-7',1,1,1,ARRAY['approved_value'],%s,true,now()+interval '30 min',NULL)",
                                 (tenant,actor,stage,"SIM-source" if stage=="source" else "SIM-model"))
                for grant in ["select on pep_tenant_role,pep_grant,pep_intent","select(tenant,id,revision,approved_value) on pep_source",
                              "update(lockpad) on pep_grant","insert on pep_intent,pep_audit,pep_read","update(disposition) on pep_intent"]:
                    ctrl.execute(sql.SQL("grant "+grant+" to {}").format(sql.Identifier(role)))
                ctrl.commit()
                sdk=LocalOperations(contract,r3port,tenant=tenant,token="sim:"+tenant)
                status,op=sdk.create_task(command,"local")
                check(tenant+"/restricted-admission",status,202)
                ports[tenant]=LocalDelivery(subject=actor,db_role=role,connect=lambda r=role,p=password:connect(r,p),
                                            client=sdk,receiver_port=delivery_port,tls_context=peer)
                requests[tenant]=GrantRequest(op["operation_id"],tenant,"summary","row-7",1,1,1,("approved_value",))
            def exercise(label, tenant, request, expected, stages, nread, nwire):
                before=len(received)
                actual=ports[tenant].deliver(request,label)
                audit=ctrl.execute("select boundary,allowed from pep_audit where delivery_id=%s order by boundary",(label,)).fetchall()
                projected=ctrl.execute("select count(*) from pep_read where delivery_id=%s",(label,)).fetchone()[0]
                check(label,[actual,audit,projected,len(received)-before],[expected,stages,nread,nwire])
            yes=[("egress",True),("source",True)]
            no=[("egress",False),("source",False)]
            for tenant in ("a","b"):
                req=requests[tenant]
                exercise("allow-"+tenant,tenant,req,"sent",yes,1,1)
                for field, change in (("purpose","other"),("policy_epoch",2),("source_epoch",2),("revision",9),
                                      ("resource","other"),("fields",("protected_value",)),("fields",())):
                    label=tenant+"-"+field+(str(len(change)) if isinstance(change,tuple) else "")
                    exercise(label,tenant,replace(req,**{field:change}),"denied",no,0,0)
                exercise("wrong-tenant-"+tenant,tenant,replace(req,tenant="b" if tenant=="a" else "a"),"denied",no,0,0)
                exercise("foreign-operation-"+tenant,tenant,replace(req,operation_id=requests["b" if tenant=="a" else "a"].operation_id),"denied",no,0,0)
                for number in ("policy_epoch","source_epoch","revision"):
                    for bad in (True,1.0,None,"1"):
                        label="typed-"+tenant+"-"+number+"-"+type(bad).__name__
                        exercise(label,tenant,replace(req,**{number:bad}),"denied",no,0,0)
            req=requests["a"]
            ctrl.execute("update pep_grant set allowed_fields='{}' where tenant='a' and boundary='egress'")
            ctrl.commit()
            exercise("egress-narrowing","a",req,"denied",[("egress",False),("source",True)],0,0)
            ctrl.execute("update pep_grant set allowed_fields=ARRAY['approved_value'] where tenant='a' and boundary='egress'")
            ctrl.execute("update pep_grant set expires_at=now()-interval '1 second' where tenant='a' and boundary='source'")
            ctrl.commit()
            exercise("source-expiry","a",req,"denied",[("egress",True),("source",False)],0,0)
            ctrl.execute("update pep_grant set expires_at=now()+interval '10 minutes' where tenant='a'");ctrl.commit()
            exercise("lost-receipt","a",req,"unknown_effect",yes,1,1)
            check("no-blind-resend",ports["a"].deliver(req,"lost-receipt"),"unknown_effect")
            check("no-duplicate-disclosure",ports["a"].deliver(req,"allow-a"),"duplicate_refused")
            check("trace-payload-conflict",ports["a"].deliver(replace(req,purpose="other"),"allow-a"),"idempotency_conflict")
            sessions["sim:a"]["read_operation"]=False
            grantfile.write_text(json.dumps(dict(environment="SIM",sessions=sessions)),encoding="utf8")
            exercise("revoked-upstream-operation","a",req,"denied",no,0,0)
            check("receiver-fields",[(set(r["packet"])=={"delivery_id","approved_value"},r["packet"]["approved_value"],r["path"],r["mtls"]) for r in received],
                  [(True,42,"/accept",True),(True,93,"/accept",True),(True,42,"/accept",True)])
            check("audit-minimal",set(col[0] for col in ctrl.execute("select column_name from information_schema.columns where table_name='pep_audit'").fetchall())
                  == {"tenant","delivery_id","boundary","binding","allowed"},True)
    finally:
        for name, data in [("observations",rows),("receiver",received)]:
            (out/(name+".jsonl")).write_text("".join(json.dumps(r)+"\n" for r in data),encoding="utf8")
    report=dict(scope="W02-T01 isolated source/egress only",assertions=len(rows),passed=sum(r["passed"] for r in rows),
                real_remote_sources=0,real_business_writes=0,formal_acceptance=False,
                pins={str(p.relative_to(ROOT).as_posix()):sha256(p.read_bytes()).hexdigest() for p in
                      [Path(__file__).resolve(),ROOT/"src/eaief/policy/local.py",ROOT/"src/eaief/policy/schema.sql",ROOT/"src/eaief/api/r3_worker.py"]},
                received=len(received))
    (out/"manifest.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
    print(len(rows),len(received))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
