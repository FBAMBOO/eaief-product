"""Isolated policy call with two independent SQL principals, epoch-bound intents and a receiver witness."""
from contextlib import closing
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import ssl
import sys
import tempfile
from threading import Thread
from time import perf_counter_ns

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import psycopg
from psycopg import sql
import rfc8785

inp,out=map(lambda s:Path(s).resolve(),sys.argv[1:])
out.mkdir(parents=True,exist_ok=False)
sys.path[:0]=[str(inp/"E2/service/code"),str(inp/"E1/labs/service/code"),str(inp/"E3/integration")]
from pg_local import isolated_pg
from policy_delivery import Govern
from sim_certs import issue
pg=inp.parent/"core-pg/pgsql/bin";os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
wire=[];results=[]
class Receiver(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        b=self.rfile.read(int(self.headers["content-length"]))
        wire.append(dict(trace=json.loads(b)["trace"],body=b.hex(),client_cert=self.connection.getpeercert() is not None))
        self.send_response(200);self.send_header("Content-Length","0");self.end_headers()
with isolated_pg(pg) as connect,connect() as ctrl,tempfile.TemporaryDirectory() as tmp:
    secret={r:secrets.token_urlsafe(24) for r in ("sima","simb")}
    key=Ed25519PrivateKey.generate();gate=Govern(connect,{"owner":key.public_key(),"k1":key.public_key()})
    bundle=dict(tenant_domain="SIM",generation=1,previous="none",signer="k1",doc=dict(roles=["reader"],audience="SIM-model",fields=["approved_value"]))
    sig=key.sign(rfc8785.dumps(bundle))
    assert gate.publish(bundle,sig)=="published"
    for ep in ("source","egress"):assert gate.install(ep,bundle,sig)=="installed"
    for r,p in secret.items():
        ctrl.execute(sql.SQL("create role {} login nosuperuser nocreaterole nobypassrls password {}").format(sql.Identifier(r),sql.Literal(p)))
    ctrl.execute("alter table head add column lockpad int")
    ctrl.execute("grant select on head,replica to sima,simb")
    ctrl.execute("grant update(lockpad) on head to sima,simb")
    for table,scope in {"data":"tenant","auth":"tenant","revoked":"left(subject,1)","audit":"left(trace,1)","send_intent":"left(trace,1)"}.items():
        ctrl.execute("alter table "+table+" enable row level security")
        ctrl.execute("alter table "+table+" force row level security")
        ctrl.execute("create policy local_tenant on "+table+" using(lower("+scope+")=right(current_user,1))")
        ctrl.execute("grant select on "+table+" to sima,simb")
    ctrl.execute("grant insert on audit,send_intent to sima,simb")
    ctrl.execute("grant update(disposition) on send_intent to sima,simb")
    ctrl.execute("grant usage on sequence audit_seq_seq to sima,simb")
    cert=Path(tmp);issue(cert)
    server=ThreadingHTTPServer(("127.0.0.1",0),Receiver)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert/"server.pem",cert/"server.key");tls.load_verify_locations(cert/"ca.pem")
    tls.verify_mode=ssl.CERT_REQUIRED;tls.verify_flags|=ssl.VERIFY_X509_STRICT;server.socket=tls.wrap_socket(server.socket,server_side=True)
    cli=ssl.create_default_context(cafile=str(cert/"ca.pem"));cli.load_cert_chain(cert/"client.pem",cert/"client.key")
    thread=Thread(target=server.serve_forever);thread.start()
    try:
        for idx,(actor,tenant,epoch,stage,expected) in enumerate([
            ("A-reader","A",1,"source",42),("A-reader","B",1,"source","denied"),("A-reader","A",2,"egress","denied"),
            ("B-reader","B",1,"source",93),("B-reader","B",1,"egress","sent"),("A-guest","A",1,"egress","denied")]):
            r="sim"+actor[0].lower()
            gate.connect=lambda:connect(r,secret[r])
            trace=actor[0]+"-"+str(idx);start=perf_counter_ns()
            with closing(http.client.HTTPSConnection("127.0.0.1",server.server_port,context=cli,timeout=4)) as sender:
                observed=gate.handoff(stage,actor,tenant,epoch,trace,sender)
            with gate.connect() as db:
                who=db.execute("select current_user,rolsuper,rolbypassrls from pg_roles where rolname=current_user").fetchone()
                foreign=db.execute("select count(*) from data where lower(tenant)<>right(current_user,1)").fetchone()[0]
                try:db.execute("update data set approved_value=9");raise AssertionError("source write privilege")
                except psycopg.errors.InsufficientPrivilege:pass
            audit=ctrl.execute("select trace,phase,subject from audit where trace=%s order by seq",(trace,)).fetchall()
            results.append(dict(trace=trace,subject=actor,sql_identity=who,epoch=epoch,stage=stage,requested_tenant=tenant,expected=expected,actual=observed,
                elapsed_ms=(perf_counter_ns()-start)/1e6,foreign_rows=foreign,audit=audit))
            assert not who[1] and not who[2] and foreign==0 and observed==expected and audit
        assert len(wire)==1 and wire[0]["trace"]=="B-4" and wire[0]["client_cert"]
        # Bind the F1 fixture's local decision to a tenant-specific PEP call before disclosure.
        sys.path.insert(0,str(inp/"F11/f1/p04"))
        import run as semantics
        fixtures={"complete":semantics.fixture(binding=semantics.Binding(tenant="A",subject="A-reader")),
                  "unknown":semantics.fixture(binding=semantics.Binding(tenant="A",subject="A-reader")),
                  "missing-hard-evidence":semantics.fixture(binding=semantics.Binding(tenant="A",subject="A-reader")),
                  "absent-template":semantics.fixture(binding=semantics.Binding(tenant="A",subject="A-reader"))}
        fixtures["unknown"]["policy"]="unknown"
        fixtures["missing-hard-evidence"]["evidence"].clear()
        fixtures["absent-template"]["caps"]=[]
        r="sima";gate.connect=lambda:connect(r,secret[r])
        for label,args in fixtures.items():
            trace="A-pre-"+label;before=len(wire)
            verdict=semantics.evaluate(**args)["decision"]
            if verdict=="Ready":
                with closing(http.client.HTTPSConnection("127.0.0.1",server.server_port,context=cli,timeout=4)) as sender:
                    disposition=gate.handoff("egress","A-reader","A",1,trace,sender)
            else:
                with gate.connect() as audit:
                    audit.execute("insert into audit(trace,phase,gen,subject) values (%s,'denied',1,'A-reader')",(trace,))
                disposition="denied"
            delta=len(wire)-before
            with connect() as witness:
                receipt=witness.execute("select trace,phase,subject,gen from audit where trace=%s order by seq",(trace,)).fetchall()
                intent=witness.execute("select disposition from send_intent where trace=%s",(trace,)).fetchall()
            phases=[i[1] for i in receipt]
            assert (phases,intent)==((["intent","sent"],[("sent",)]) if label=="complete" else (["denied"],[]))
            results.append(dict(trace=trace,stage="signed-prerequisite",decision=verdict,actual=disposition,deliveries=delta,audit=receipt,intent=intent))
            assert delta==(1 if label=="complete" else 0) and disposition==("sent" if label=="complete" else "denied"),(label,verdict,disposition)

    finally:server.shutdown();server.server_close();thread.join()
(out/"observations.json").write_text(json.dumps(dict(checks=results,wire=wire),indent=2),"utf8")
