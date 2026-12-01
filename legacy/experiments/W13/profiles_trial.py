"""Exercise four deployment contracts locally with independent operator roles, recovery and real loopback observation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    profiles=json.loads((inputs/"E1/labs/operations/profiles.json").read_bytes())
    frozen=json.loads((inputs/"F11/contracts/deployment_profile.example.json").read_bytes())
    management=json.loads((inputs/"F11/contracts/control_plane_operations.json").read_bytes())
    roles={operation["id"]:operation["eligible_roles"][0] for operation in management["operations"]}
    keys={role:secrets.token_bytes(32) for role in set(roles.values())}
    cmdlog=[]
    results=[]
    def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
    def bind(key,obj):return hmac.digest(keys[key],canonical(obj),"sha256")
    def ck(profile,case,actual,expected):
        results.append(dict(profile=profile,case=case,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError((profile,case,actual,expected))
    with TemporaryDirectory() as tmp:
        db=Path(tmp,"manager.sqlite")
        witness=Path(tmp,"receiver.sqlite")
        with closing(sqlite3.connect(witness)) as receiver,receiver:
            receiver.execute("create table ingress(profile,revision,payload)")
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                v=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if set(v)!={"profile","revision","payload"} or self.path!="/fixture":
                    self.send_error(400);return
                with closing(sqlite3.connect(witness)) as ledger,ledger:
                    ledger.execute("insert into ingress values(?,?,?)",(v["profile"],v["revision"],v["payload"]))
                self.send_response(204);self.end_headers()
            def log_message(self,*args):pass
        def ingress(name):
            with closing(sqlite3.connect(witness)) as reader:
                return reader.execute("select revision,payload from ingress where profile=? order by rowid",(name,)).fetchall()
        def setup(conn):
            conn.executescript("create table live(profile primary key,revision integer,body,quarantined);"
                               "create table decision(profile,rev,verb,digest,role,mac,primary key(profile,rev,verb,digest));"
                               "create table log(id integer primary key,profile,rev,verb,digest);")
        with HTTPServer(("127.0.0.1",0),Receiver) as endpoint,closing(sqlite3.connect(db)) as state:
            thread=Thread(target=endpoint.serve_forever);thread.start()
            def operate(name,before,next_config,verb,role,seal,observations,dbconn=state):
                body=canonical(next_config)
                stmt={"profile":name,"previous":before,"sha":sha256(body).hexdigest(),"verb":verb}
                permitted=(type(before) is int and before>=0 and type(next_config["key_epoch"]) is int and next_config["key_epoch"]>0 and role==roles[verb] and hmac.compare_digest(bind(role,stmt),seal) and next_config["environment"]=="SIM"
                           and next_config["egress_default"]=="deny" and next_config["secret_refs"]==["ref:fixture-key"]
                           and next_config["allowed_destinations"]==["sim-local"] and
                           next_config["data_residency"]=="SIM-zone" and next_config["network"]["listener"]=="127.0.0.1")
                if not permitted:return "denied"
                live=dbconn.execute("select revision from live where profile=?",(name,)).fetchone()
                if live!=(before,):return "stale"
                if verb in ("config_validate","config_propose"):
                    if verb=="config_validate" and next_config["migration_columns"]!=["id","revision"]:
                        return "invalid"
                    with dbconn:
                        dbconn.execute("insert or replace into decision values(?,?,?,?,?,?)",(name,before,verb,stmt["sha"],role,seal))
                    return "valid" if verb=="config_validate" else "proposed"
                if verb=="config_activate":
                    with dbconn:
                        actual=dbconn.execute("select verb,role,mac from decision where profile=? and rev=? and digest=?",
                                              (name,before,stmt["sha"])).fetchall()
                        if {v for v,issuer,signature in actual if issuer==roles[v] and hmac.compare_digest(
                                bind(issuer,{**stmt,"verb":v}),signature)}!={"config_propose","config_validate"}:
                            return "missing-bound-validation"
                        changed=dbconn.execute("update live set revision=revision+1,body=?,quarantined=0 where profile=? and revision=?",(body,name,before))
                        if changed.rowcount!=1:
                            return "stale"
                        dbconn.execute("insert into log(profile,rev,verb,digest) values(?,?,?,?)",(name,before+1,verb,stmt["sha"]))
                    return "activated"
                raise ValueError(verb)
            try:
                setup(state)
                for name,template in profiles.items():
                    base={**frozen,"deployment_mode":name,"secret_refs":["ref:fixture-key"],"allowed_destinations":["sim-local"],
                          "data_residency":"SIM-zone","model_egress":{"logical_zone":template["model_zone"],"measured_route":"sim-local"},
                          "network":{"listener":"127.0.0.1","logical_core":template["core_zone"],"logical_source":template["source_zone"]},
                          "identity":{"issuer":"SIM-idp","audience":"fixture"},"migration_columns":["id","revision"],"key_epoch":1}
                    with state:state.execute("insert into live values(?,0,?,1)",(name,canonical(base)))
                    ck(name,"profile-fields",set(frozen)<=set(base),True)
                    def command(config,verb,before,obs,role=None):
                        role=role or roles[verb]
                        stmt={"profile":name,"previous":before,"sha":sha256(canonical(config)).hexdigest(),"verb":verb}
                        disposition=operate(name,before,config,verb,role,bind(role,stmt),obs)
                        cmdlog.append(dict(**stmt,role=role,disposition=disposition))
                        return disposition
                    def staged(config,revision):
                        d=sha256(canonical(config)).hexdigest()
                        p=command(config,"config_propose",revision,{})
                        v=command(config,"config_validate",revision,{})
                        return {k:d for k,success in [("propose",p=="proposed"),("validate",v=="valid")] if success}
                    def forward(label,destination,key_epoch):
                        rev,body,blocked=state.execute("select revision,body,quarantined from live where profile=?",(name,)).fetchone()
                        config=json.loads(body)
                        if blocked or destination not in config["allowed_destinations"] or type(key_epoch) is not int or key_epoch!=config["key_epoch"]:
                            return "denied"
                        with closing(http.client.HTTPConnection("127.0.0.1",endpoint.server_port,timeout=3)) as client:
                            client.request("POST","/fixture",json.dumps(dict(profile=name,revision=rev,payload=label)))
                            res=client.getresponse();res.read()
                            return "delivered" if res.status==204 else "unknown"
                    ck(name,"pre-migration-quarantine",forward("before","sim-local",1),"denied")
                    bad={**base,"migration_columns":["id"]}
                    prereqs=staged(bad,0)
                    ck(name,"failed-migration",command(bad,"config_activate",0,prereqs),"missing-bound-validation")
                    ck(name,"failed-migration-no-traffic",ingress(name),[])
                    fabricated={"validate":sha256(canonical(base)).hexdigest(),"propose":sha256(canonical(base)).hexdigest()}
                    ck(name,"no-caller-supplied-qualification",command(base,"config_activate",0,fabricated),"missing-bound-validation")
                    prereqs=staged(base,0)
                    ck(name,"wrong-operator",command(base,"config_activate",0,prereqs,role=roles["config_propose"]),"denied")
                    ck(name,"deploy",command(base,"config_activate",0,prereqs),"activated")
                    ck(name,"unqualified-destination",forward("outside","unknown",1),"denied")
                    ck(name,"local-first-receipt",forward("v1","sim-local",1),"delivered")
                    for invalid in (True,1.0,"1"):
                        tag=type(invalid).__name__
                        ck(name,"reject-key-"+tag,forward("invalid","sim-local",invalid),"denied")
                        ck(name,"reject-revision-"+tag,command(base,"config_propose",invalid,{}),"denied")
                        ck(name,"reject-next-key-"+tag,command({**base,"key_epoch":invalid},"config_propose",1,{}),"denied")
                    ck(name,"duplicate-migration-column",command({**base,"migration_columns":["id","revision","revision"]},"config_validate",1,{}),"invalid")
                    backup=Path(tmp,name+"-backup.sqlite")
                    with closing(sqlite3.connect(backup)) as dest:state.backup(dest)
                    rotated={**base,"key_epoch":2}
                    ck(name,"rolling-config",command(rotated,"config_activate",1,staged(rotated,1)),"activated")
                    ck(name,"superseded-key",forward("old","sim-local",1),"denied")
                    ck(name,"rotated-key",forward("v2","sim-local",2),"delivered")
                    ck(name,"stale-activation",command(base,"config_activate",0,prereqs),"stale")
                    with closing(sqlite3.connect(backup)) as recovered,recovered:
                        recovered.execute("update live set quarantined=1")
                        rr,q=recovered.execute("select revision,quarantined from live where profile=?",(name,)).fetchone()
                        ck(name,"restore-isolated",[rr,q],[1,1])
                    # Roll back the application configuration while retaining the current key.
                    back={**base,"key_epoch":2,"rolls_back_profile_revision":1}
                    ck(name,"bounded-rollback",command(back,"config_activate",2,staged(back,2)),"activated")
                    ck(name,"observed-pre-rollback-effects",ingress(name),[(1,"v1"),(2,"v2")])
                    ck(name,"revisions",state.execute("select rev from log where profile=? order by id",(name,)).fetchall(),[(1,),(2,),(3,)])
                    pair=[{**back,"key_epoch":epoch} for epoch in (8,9)]
                    for config in pair:staged(config,3)
                    gate=Barrier(2)
                    def compete(config):
                        stmt={"profile":name,"previous":3,"sha":sha256(canonical(config)).hexdigest(),"verb":"config_activate"}
                        with closing(sqlite3.connect(db,timeout=8)) as rival:
                            def intercept(sql):
                                if sql.lower().startswith("update live set revision"):
                                    gate.wait(timeout=5)
                            rival.set_trace_callback(intercept)
                            return operate(name,3,config,"config_activate",roles["config_activate"],
                                           bind(roles["config_activate"],stmt),{},dbconn=rival)
                    with ThreadPoolExecutor(max_workers=2) as pool:outcomes=list(pool.map(compete,pair))
                    ck(name,"two-racing-activations",sorted(outcomes),["activated","stale"])
                    target=state.execute("select revision,body from live where profile=?",(name,)).fetchone()
                    ck(name,"single-winner-durable-config",[target[0],json.loads(target[1])["key_epoch"]],[4,pair[outcomes.index("activated")]["key_epoch"]])
                    ck(name,"single-winner-audit-row",state.execute("select count(*) from log where profile=? and rev=4",(name,)).fetchone()[0],1)
            finally:
                endpoint.shutdown();thread.join()
        with closing(sqlite3.connect(witness)) as reader:
            receipts=reader.execute("select profile,revision,payload from ingress order by rowid").fetchall()
    for name,content in (("observations",results),("commands",cmdlog),("receiver",receipts)):
        (out/(name+".jsonl")).write_text("".join(json.dumps(row)+"\n" for row in content),encoding="utf8")
    print(len(results),len(cmdlog),len(receipts))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
