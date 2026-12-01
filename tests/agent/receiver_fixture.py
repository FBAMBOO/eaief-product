"""Set up the W02 dual boundary and an independent mTLS recipient for the checkpoint revision."""
from contextlib import closing,contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import secrets
import sqlite3
import ssl
import sys
from threading import Thread

from psycopg import sql
from eaief.policy.local import GrantRequest,LocalDelivery


@contextmanager
def receiver_fixture(root,inputs,directory,execution,broker,request,state):
    sys.path.insert(0,str(inputs/"E3/integration"))
    from sim_certs import issue
    certs=directory/"mtls"
    certs.mkdir()
    issue(certs)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certs/"server.pem",certs/"server.key")
    tls.verify_mode=ssl.CERT_REQUIRED
    tls.load_verify_locations(certs/"ca.pem")
    client_tls=ssl.create_default_context(cafile=certs/"ca.pem")
    client_tls.load_cert_chain(certs/"client.pem",certs/"client.key")
    sink=directory/"independent-receiver.sqlite"
    with closing(sqlite3.connect(sink)) as db,db:
        db.execute("CREATE TABLE receive(id TEXT PRIMARY KEY,bytes BLOB NOT NULL,peer TEXT NOT NULL)")
    lost=[False]
    class Receipt(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path!="/accept":self.send_error(404);return
            data=self.rfile.read(int(self.headers["Content-Length"]))
            item=json.loads(data)
            with closing(sqlite3.connect(sink)) as db,db:
                db.execute("INSERT OR IGNORE INTO receive VALUES(?,?,?)",
                           (item["delivery_id"],data,sha256(self.connection.getpeercert(binary_form=True)).hexdigest()))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"acknowledgement unavailable" if lost[0] else sha256(data).hexdigest().encode())
        def log_message(self,*args):pass
    role="m14_limited_egress"
    tenant=request["tenant"]
    epoch=1
    operation=request["intent"]
    subject="host-projection"
    resource="checkpoint-"+str(state["revision"])
    gateway=execution["admin"]
    gateway.execute((root/"src/eaief/policy/schema.sql").read_text("utf8"))
    gateway.execute((root/"adapters/agent/reference/source_constraint.sql").read_text("utf8"))
    key=secrets.token_urlsafe(32)
    gateway.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role),sql.Literal(key)))
    gateway.execute("INSERT INTO pep_tenant_role VALUES (%s,%s)",(role,tenant))
    gateway.execute("INSERT INTO pep_source VALUES (%s,%s,1,%s,%s)",(tenant,resource,state["revision"],"fixture-private"))
    for side,audience in (("source","SIM-source"),("egress","SIM-model")):
        gateway.execute("INSERT INTO pep_grant VALUES (%s,%s,%s,'summary',%s,1,1,1,ARRAY['approved_value'],%s,true,now()+interval '30 min',NULL)",
                        (tenant,subject,side,resource,audience))
    for grant in ("SELECT ON pep_tenant_role,pep_grant,pep_intent","SELECT(tenant,id,revision,approved_value) ON pep_source",
                  "UPDATE(lockpad) ON pep_grant","INSERT ON pep_intent,pep_audit,pep_read","UPDATE(disposition) ON pep_intent"):
        gateway.execute(sql.SQL("GRANT "+grant+" TO {}").format(sql.Identifier(role)))
    class Operation:
        def get_operation(self,intent):
            row=broker.status(tenant,intent)
            return (200,row) if row is not None else (404,{})
    client=Operation()
    client.tenant=tenant
    with ThreadingHTTPServer(("127.0.0.1",0),Receipt) as endpoint:
        endpoint.socket=tls.wrap_socket(endpoint.socket,server_side=True)
        worker=Thread(target=endpoint.serve_forever)
        worker.start()
        try:
            delivery=LocalDelivery(subject=subject,db_role=role,connect=lambda:execution["connect"](role,key),
                                   client=client,receiver_port=endpoint.server_port,tls_context=client_tls)
            grant=GrantRequest(operation,tenant,"summary",resource,1,epoch,epoch,("approved_value",))
            yield dict(port=delivery,grant=grant,sink=sink,lost=lost)
        finally:
            endpoint.shutdown()
            worker.join()
