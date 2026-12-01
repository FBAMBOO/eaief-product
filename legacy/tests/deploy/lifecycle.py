"""Replay the M16 card through its operational API and a separate durable local receiver."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops/deploy"))
from manager import Deployments, Denied, PROFILES, ROLES, digest, encode, initialize


def run(inputs, out):
    out.mkdir(parents=True,exist_ok=False)
    checks = []
    def check(case, actual, expected):
        checks.append(dict(profile=profile,case=case,actual=actual,expected=expected,passed=actual==expected))
        if actual != expected:
            raise AssertionError(checks[-1])
    templates=json.loads((inputs/"E1/labs/operations/profiles.json").read_bytes())
    frozen=json.loads((inputs/"F11/contracts/deployment_profile.example.json").read_bytes())
    with TemporaryDirectory(prefix="eaief-m16-") as temp:
        root=Path(temp)
        store=root/"deploy.sqlite"
        sink=root/"receiver.sqlite"
        initialize(store)
        tenant="sim-development"
        keys={r:secrets.token_urlsafe(32) for r in set(ROLES.values())}
        with closing(sqlite3.connect(store)) as db,db:
            for name in PROFILES:
                db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)",(tenant,name))
                for role,token in keys.items():
                    db.execute("INSERT INTO authority VALUES(?,?,?,?,?,?,?)",
                               (digest(token.encode()),tenant,name,role,"operator-"+role,int(time.time())+3600,1))
        with closing(sqlite3.connect(sink)) as db,db:
            db.execute("CREATE TABLE receiver(tenant,profile,revision,request_key,label,PRIMARY KEY(tenant,profile,request_key))")
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path!="/fixture" or set(data)!={"tenant","profile","revision","request_key","label"}:
                    self.send_error(400)
                    return
                with closing(sqlite3.connect(sink)) as ledger,ledger:
                    ledger.execute("INSERT INTO receiver VALUES(?,?,?,?,?)",tuple(data[k] for k in
                                   ("tenant","profile","revision","request_key","label")))
                self.send_response(204 if data["label"]!="lost" else 503)
                self.end_headers()
            def log_message(self,*args):
                pass
        def rows(path,sql,parameters=()):
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as rd:
                return list(map(list,rd.execute(sql,parameters)))
        def change(sql,parameters):
            with closing(sqlite3.connect(store)) as db,db:
                db.execute(sql,parameters)
        with HTTPServer(("127.0.0.1",0),Receiver) as http:
            thread=Thread(target=http.serve_forever,daemon=True)
            thread.start()
            key=secrets.token_bytes(32)
            api=Deployments(store,tenant,key,http.server_port)
            try:
                for profile,base in PROFILES.items():
                    config=dict(base)
                    seq=0
                    def call(verb,rev,data=None,*,uid=None,token=None,controller=api):
                        nonlocal seq
                        seq+=1
                        try:
                            return controller.command(token or keys[ROLES[verb]],profile,verb,rev,uid or f"case-{seq}",data)
                        except Denied as exc:
                            return str(exc)
                    def stage(body,revision):
                        check("propose",call("config_propose",revision,body)["candidate_sha256"],digest(encode(body)))
                        check("validate",call("config_validate",revision,body)["candidate_sha256"],digest(encode(body)))
                    def traffic(label,epoch,destination="sim-local"):
                        return {"label":label,"key_epoch":epoch,"destination":destination}
                    def receipts():
                        return rows(sink,"SELECT revision,label FROM receiver WHERE profile=? ORDER BY rowid",(profile,))
                    check("contract-fields",set(frozen)<=set(base),True)
                    check("logical-zones",[base["network"]["core_zone"],base["network"]["source_zone"],base["model_egress"]["logical_zone"]],
                          [templates[profile][k] for k in ("core_zone","source_zone","model_zone")])
                    check("signed-roles",config["roles"],templates[profile]["roles"])
                    check("before-activate",call("fixture_send",0,traffic("before",1)),"QUARANTINED")
                    check("self-reported-validator",call("config_activate",0,config),"APPROVAL_REQUIRED")
                    for field,new in (("allowed_destinations",["remote"]),("data_residency","unknown"),
                                      ("identity",{"issuer":"someone"}),("secret_refs",["raw"]),
                                      ("model_egress",{"route":"remote"})):
                        check("policy-"+field,call("config_propose",0,{**config,field:new}),"POLICY_MISMATCH")
                    for bad in (True,"1",1.0,-1):
                        check("ill-typed/prior",call("config_propose",bad,config),"INVALID_REQUEST")
                        check("ill-typed/key",call("config_propose",0,{**config,"key_epoch":bad}),"INVALID_CONFIGURATION")
                    broken={**config,"schema_version":7}
                    call("config_propose",0,broken)
                    check("real-migration-rejected",call("config_validate",0,broken),"MIGRATION_FAILED")
                    check("broken-stays-inactive",call("config_activate",0,broken),"APPROVAL_REQUIRED")
                    check("zero-failed-migration-effects",receipts(),[])
                    stage(config,0)
                    validator=(tenant,profile,"validator")
                    change("UPDATE authority SET enabled=0 WHERE tenant=? AND profile=? AND role=?",validator)
                    check("withdrawn-dry-run-issuer",call("config_activate",0,config),"DENIED_OR_NOT_FOUND")
                    change("UPDATE authority SET enabled=1 WHERE tenant=? AND profile=? AND role=?",validator)
                    change("UPDATE authority SET actor='operator-admin' WHERE tenant=? AND profile=? AND role=?",
                           (tenant,profile,"release_manager"))
                    check("distinct-releaser",call("config_activate",0,config),"SEPARATION_REQUIRED")
                    change("UPDATE authority SET actor='operator-release_manager' WHERE tenant=? AND profile=? AND role=?",
                           (tenant,profile,"release_manager"))
                    check("wrong-role",call("config_activate",0,config,token=keys["backup_operator"]),"DENIED_OR_NOT_FOUND")
                    check("activate",call("config_activate",0,config,uid="enable")["revision"],1)
                    check("retry",call("config_activate",0,config,uid="enable")["revision"],1)
                    check("conflicting-key",call("config_activate",0,broken,uid="enable"),"IDEMPOTENCY_CONFLICT")
                    check("health",call("health",1)["candidate_sha256"],digest(encode(config)))
                    check("remote-blocked",call("fixture_send",1,traffic("wrong",1,"outside")),"DENIED_OR_NOT_FOUND")
                    check("one-receipt",call("fixture_send",1,traffic("first",1),uid="first")["status"],"sent")
                    check("retry-receipt",call("fixture_send",1,traffic("first",1),uid="first")["status"],"sent")
                    snap=call("backup",1)["encrypted_snapshot_ref"]
                    encrypted=rows(store,"SELECT blob FROM backups WHERE pin=?",(snap,))[0][0]
                    check("protected-snapshot",digest(encrypted)==snap and b"sim-development" not in encrypted,True)
                    upgraded={**config,"application_version":"2","schema_version":2,"key_epoch":2}
                    stage(upgraded,1)
                    check("rollout",call("config_activate",1,upgraded)["revision"],2)
                    check("old-key-rejected",call("fixture_send",2,traffic("old",1)),"DENIED_OR_NOT_FOUND")
                    check("rotated-key",call("fixture_send",2,traffic("rotated",2))["status"],"sent")
                    rollback={**config,"rolls_back_revision":1,"key_epoch":2}
                    check("old-key-rollback",call("config_propose",2,config),"RETIRED_KEY")
                    stage(rollback,2)
                    check("rollback-current-key",call("config_activate",2,rollback)["revision"],3)
                    check("effects-survive-rollback",receipts(),[[1,"first"],[2,"rotated"]])
                    target=call("restore_isolated",3,snap)["isolation_ref"]
                    check("isolated",rows(store,"SELECT state FROM recovery WHERE ref=?",(target,)),[["isolated"]])
                    check("release-without-independent",call("restore_enable_traffic",3,target),"APPROVAL_REQUIRED")
                    check("independent-verify",call("verify_restore",3,target)["revision"],3)
                    prior=rows(store,"SELECT pin FROM history WHERE tenant=? AND profile=? AND revision=2",(tenant,profile))[0][0]
                    change("UPDATE history SET pin=? WHERE tenant=? AND profile=? AND revision=2",("0"*64,tenant,profile))
                    check("failed historical pin at final release",call("restore_enable_traffic",3,target),"RECOVERY_BLOCKED")
                    check("failed historical pin at new restore",call("restore_isolated",3,snap),"RECOVERY_BLOCKED")
                    change("UPDATE history SET pin=? WHERE tenant=? AND profile=? AND revision=2",(prior,tenant,profile))
                    check("cutover",call("restore_enable_traffic",3,target)["activation_ref"],target)
                    check("active-current-data",rows(store,"SELECT epoch,serving_ref FROM live WHERE tenant=? AND profile=?",
                          (tenant,profile)),[[2,target]])
                    check("same-old-key-after-restore",call("fixture_send",3,traffic("restored-old",1)),"DENIED_OR_NOT_FOUND")
                    check("alien-tenant",call("health",3,controller=Deployments(store,"other",key,http.server_port)),"DENIED_OR_NOT_FOUND")
                    competitors=[{**upgraded,"key_epoch":k} for k in (3,4)]
                    for body in competitors:
                        stage(body,3)
                    gate=Barrier(2)
                    def compete(pair):
                        n,body=pair
                        gate.wait()
                        result=call("config_activate",3,body,uid=f"racer-{n}")
                        return result if isinstance(result,str) else result["stage"]
                    with ThreadPoolExecutor(2) as pool:
                        answers=list(pool.map(compete,enumerate(competitors)))
                    check("single-race-winner",sorted(answers),["STALE_REVISION","active"])
                    check("one-revision-in-history",rows(store,"SELECT count(*) FROM history WHERE tenant=? AND profile=? "
                          "AND revision=4",(tenant,profile)),[[1]])
                    check("restarted-controller",call("health",4,controller=Deployments(store,tenant,key,http.server_port))["revision"],4)
                    epoch=competitors[answers.index("active")]["key_epoch"]
                    check("lost-reply",call("fixture_send",4,traffic("lost",epoch),uid="lost")["status"],"unknown")
                    check("no-repeat-uncertain",call("fixture_send",4,traffic("lost",epoch),uid="lost")["status"],"unknown")
                    isolated=call("restore_isolated",4,snap)["isolation_ref"]
                    check("uncertain-holds-restore",call("verify_restore",4,isolated),"RECOVERY_BLOCKED")
                    check("independent-irreversible-source",receipts(),[[1,"first"],[2,"rotated"],[4,"lost"]])
                    check("audit-pairs",rows(store,"SELECT outcome FROM audit WHERE profile=? AND verb='fixture_receipt' ORDER BY id",
                                             (profile,)),[["sent"],["sent"],["unknown"]])
            finally:
                http.shutdown()
                thread.join()
        for name,table,path in (("audit","audit",store),("receipts","receiver",sink),("history","history",store)):
            with closing(sqlite3.connect(path)) as conn:
                conn.row_factory=sqlite3.Row
                records=[{k:(json.loads(v) if isinstance(v,bytes) else v) for k,v in dict(row).items()}
                         for row in conn.execute("SELECT * FROM "+table+" ORDER BY rowid")]
            (out/(name+".jsonl")).write_bytes(b"".join(encode(row)+b"\n" for row in records))
    (out/"checks.jsonl").write_bytes(b"".join(encode(row)+b"\n" for row in checks))
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    card=next(row["detail"] for row in dag["nodes"] if row["id"]=="W13-T01")
    files=[*sorted((ROOT/"ops/deploy").glob("*")),Path(__file__)]
    manifest=dict(node_id="W13-T01",producer_id="Codex /root/platform",assertions=len(checks),
                  inputs={name:digest((inputs/name).read_bytes()) for name in [*card["inputs"],"E1/labs/operations/profiles.json"]},
                  sources={p.relative_to(ROOT).as_posix():digest(p.read_bytes()) for p in files if p.is_file()},
                  evidence={p.name:digest(p.read_bytes()) for p in sorted(out.glob("*.jsonl"))},python=sys.version,
                  tested="Four logical deployment profiles, fixed local receiver, in-database canary and separated durable configuration controls",
                  limits="No physical cloud, managed IdP, KMS, enterprise backup or fleet rollout. Snapshots cover one logical deployment configuration.",
                  inventory="audit, isolated readback of independent receipt store, immutable revision history, per-case expectations",
                  reproduce="service/python.exe -I -B tests/deploy/lifecycle.py .runtime/verified <new-output>")
    (out/"manifest.json").write_bytes(json.dumps(manifest,ensure_ascii=False,indent=2).encode()+b"\n")
    print(len(checks),digest((out/"manifest.json").read_bytes()))


if __name__=="__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:]))
