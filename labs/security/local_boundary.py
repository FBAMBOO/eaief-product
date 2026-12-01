"""F0 two-tenant custody and egress probe using ephemeral mutual-TLS identities."""
from contextlib import closing, contextmanager
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
from pathlib import Path
import sqlite3
import ssl
import sys
import tempfile
import threading


def cert_hash(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text())).hexdigest()


@contextmanager
def endpoint(keys, handler, trusted):
    with HTTPServer(("127.0.0.1", 0), handler) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(keys / "server.pem", keys / "server.key")
        for party in trusted:
            context.load_verify_locations(cafile=str(party / "ca.pem"))
        context.verify_mode = ssl.CERT_REQUIRED
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def request(keys, server, port, operation, body):
    ctx = ssl.create_default_context(cafile=str(server / "ca.pem"))
    ctx.load_cert_chain(keys / "client.pem", keys / "client.key")
    with closing(http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)) as client:
        client.request("POST", "/"+operation, json.dumps(body).encode(), {"Content-Type":"application/json"})
        response = client.getresponse()
        return [response.status, json.loads(response.read())]


def probe(cert_source, out):
    out.mkdir(parents=True, exist_ok=False)
    spec = importlib.util.spec_from_file_location("sim_certificates", cert_source)
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    with tempfile.TemporaryDirectory(prefix="eaief-boundary-") as td:
        root = Path(td)
        roles = ("authority","reader-a","reader-b","hold-a","release-a","hold-b","broker","sink","foreign")
        keys = {role:root/role for role in roles}
        for folder in keys.values():
            folder.mkdir()
            generator.issue(folder)
        identities = {cert_hash(p/"client.pem"):role for role,p in keys.items()}
        store = root/"authority.sqlite"
        with closing(sqlite3.connect(store)) as db, db:
            db.executescript("create table live(tenant primary key,version,body);"
                             "create table escrow(tenant,revision,body,primary key(tenant,revision));"
                             "create table delivery(id primary key, state);"
                             "create table budget(remaining);insert into budget values(3);"
                             "create table policy(key_epoch,port);"
                             "insert into live values('a',1,42),('b',1,53);")
        observed, audit, checks = [], [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                who = identities[hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()]
                verb = self.path.removeprefix("/")
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code, value = self.handle_operation(who, verb, body)
                audit.append(dict(who=who, operation=verb, tenant=body.get("tenant"), status=code, response=value))
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

        class Sink(Handler):
            def handle_operation(self, who, verb, body):
                if who != "broker" or verb != "receive":
                    return 403, None
                observed.append(body)
                return 200, len(observed)

        class Custody(Handler):
            def handle_operation(self, who, verb, body):
                tenant, rev = body["tenant"], body["rev"]
                with closing(sqlite3.connect(store)) as db, db:
                    item = db.execute("select body from live where tenant=? and version=?", (tenant,rev)).fetchone()
                    if verb=="hold" and who=="hold-"+tenant and item:
                        db.execute("insert or ignore into escrow values(?,?,?)",(tenant,rev,item[0]))
                        return 200, "held"
                    if verb=="release" and who=="release-"+tenant:
                        db.execute("delete from escrow where tenant=? and revision=?", (tenant,rev))
                        return 200, "released"
                    if verb=="replace" and who=="authority" and item:
                        db.execute("update live set version=version+1,body=? where tenant=?",(body["value"],tenant))
                        return 200, "replaced"
                    if verb=="read" and who=="reader-"+tenant and item:
                        return 200, item[0]
                    if verb=="custody-read" and who=="hold-"+tenant:
                        saved=db.execute("select body from escrow where tenant=? and revision=?",(tenant,rev)).fetchone()
                        if saved:
                            return 200, saved[0]
                    return 403, None

        def check(name, actual, expected):
            checks.append(dict(case=name,actual=actual,expected=expected))
            if actual != expected:
                raise AssertionError(name)

        with endpoint(keys["authority"], Custody, list(keys.values())) as port:
            def action(label, role, verb, tenant, rev, expected, **opts):
                check(label,request(keys[role], keys["authority"], port, verb, dict(tenant=tenant,rev=rev,**opts)),expected)
            action("custodian preserves", "hold-a","hold","a",1,[200,"held"])
            action("foreign custodian refused","hold-b","hold","a",1,[403,None])
            action("holder cannot release","hold-a","release","a",1,[403,None])
            action("same ID replaced","authority","replace","a",1,[200,"replaced"],value=63)
            action("old version inaccessible","reader-a","read","a",1,[403,None])
            action("new version readable","reader-a","read","a",2,[200,63])
            action("ordinary reader cannot inspect preserved","reader-a","custody-read","a",1,[403,None])
            action("escrow retains original","hold-a","custody-read","a",1,[200,42])
            action("separate release principal","release-a","release","a",1,[200,"released"])
            action("held copy gone","hold-a","custody-read","a",1,[403,None])
            action("tenant B still live","reader-b","read","b",1,[200,53])

        with endpoint(keys["sink"], Sink, [keys["broker"]]) as port, endpoint(keys["foreign"], Sink, [keys["broker"]]) as wrong:
            with closing(sqlite3.connect(store)) as db, db:
                db.execute("insert into policy values(2,?)",(port,))
            def allowed(db, key, target, version, principal):
                policy = db.execute("select key_epoch,port from policy").fetchone()
                if principal=="reader-a" and (key,target)==policy:
                    return db.execute("select body from live where tenant='a' and version=?", (version,)).fetchone()
                return None

            def submit(op, key, target, version, principal="reader-a", interval=None, probe_lock=False):
                with closing(sqlite3.connect(store)) as db, db:
                    db.execute("begin immediate")
                    previous = db.execute("select state from delivery where id=?",(op,)).fetchone()
                    if previous:
                        return previous[0]
                    live = allowed(db,key,target,version,principal)
                    if not live or not db.execute("update budget set remaining=remaining-1 where remaining>0").rowcount:
                        return "deny"
                    db.execute("insert into delivery values(?,'unknown')",(op,))
                if interval:
                    interval()
                with closing(sqlite3.connect(store)) as db, db:
                    db.execute("begin immediate")
                    live = allowed(db,key,target,version,principal)
                    if not live:
                        db.execute("update delivery set state='held' where id=?", (op,))
                        return "held"
                    if probe_lock:
                        with closing(sqlite3.connect(store,timeout=.05)) as writer:
                            try:
                                writer.execute("update live set version=version+1 where tenant='a'")
                            except sqlite3.OperationalError as error:
                                check("concurrent source change waits for release",error.sqlite_errorcode,sqlite3.SQLITE_BUSY)
                            else:
                                raise AssertionError("source not fenced during synchronous release")
                    request(keys["broker"],keys["sink"],target,"receive",dict(operation=op,value=live[0]))
                # Drop the acknowledgement here, after the real receiver observed the projection.
                return "unknown"

            check("target change",submit("m1",2,wrong,2),"deny")
            check("old key epoch",submit("m2",1,port,2),"deny")
            check("source revision change",submit("m3",2,port,1),"deny")
            check("resumed account mismatch",submit("m4",2,port,2,"reader-b"),"deny")
            try:
                request(keys["foreign"],keys["sink"],port,"receive",dict(value="synthetic"))
            except (OSError, http.client.HTTPException):
                check("untrusted client certificate", len(observed), 0)
            else:
                raise AssertionError("wrong certificate accepted")
            def revise():
                with closing(sqlite3.connect(store)) as writer, writer:
                    writer.execute("update live set version=3 where tenant='a'")
            check("source changed after intent",submit("changed",2,port,2,interval=revise),"held")
            def interrupted():
                raise InterruptedError("SIM crash after durable intent")
            try:
                submit("interrupted",2,port,3,interval=interrupted)
            except InterruptedError:
                check("crash before send does not auto-resume",submit("interrupted",2,port,3),"unknown")
            check("send acknowledgement lost",submit("m5",2,port,3,probe_lock=True),"unknown")
            check("reopen durable unknown",submit("m5",2,port,3),"unknown")
            check("over budget",submit("m6",2,port,3),"deny")
            check("only one observed effect",observed,[dict(operation="m5",value=63)])
        with closing(sqlite3.connect(store)) as db:
            durable = dict(budget=db.execute("select remaining from budget").fetchone()[0],
                           effects=db.execute("select id,state from delivery").fetchall())
        record = dict(checks=checks, custody_tls_audit=audit, sink_readback=observed, authority_readback=durable,
                      certificate_fingerprints=identities, unobserved_provider_usage=None, external_c3_grants=0)
        (out/"observations.json").write_text(json.dumps(record,indent=2),encoding="utf8")


if __name__=="__main__":
    probe(*(Path(s) for s in sys.argv[1:]))
