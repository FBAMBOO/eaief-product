"""Exercise a bounded context projection command through frozen admission and the E2 source/egress PEPs."""
import argparse
from contextlib import closing, ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import ProxyHandler, build_opener, Request
from wsgiref.simple_server import make_server, WSGIRequestHandler

HERE=Path(__file__).resolve().parent

def write(p,v):
    p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding="utf8")

def dump(p,items):
    p.write_text("".join(json.dumps(v,ensure_ascii=False)+"\n" for v in items),encoding="utf8")

def run(a):
    out,e1,e2,f1=[x.resolve() for x in (a.out,a.e1,a.e2,a.f1)]
    out.mkdir(parents=True,exist_ok=False)
    sys.path[:0]=[str(e2/"service/code"),str(e1/"labs/service/code"),str(f1/"f1/p01"),str(e2/"context"),str(e2/"reasoning")]
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    sys.path.insert(0,str(HERE))
    from sim_certs import issue
    from policy_delivery import Govern
    from pg_local import isolated_pg
    from projection import project
    from candidate import discover
    import server as admission
    rules=[dict(action="disclose",jurisdiction="SIM",requires=["permitted-field","source-record","one-reference"])]
    scope=dict(domains=["catalog"],environment="SIM",purpose="read-current",resource_ids=["unit:7"],data_classes=["internal"],constraints=["aggregate_only"])
    path="/v2/tasks/local/context-projections"
    cmd="project_context"
    checkpoints=[]
    outcomes=[];attempts=[];packets=[];models=[];probes=[];outbox_rows=[]
    def check(case,want,got):
        outcomes.append(dict(case=case,expected=want,actual=got,passed=want==got))
        dump(out/"checks.jsonl",outcomes)
        if want!=got: raise AssertionError((case,want,got))
    def create_service(db,core_class):
        sessions={"SIM-A":("sim","reader-a","requester"),"SIM-B":("second","reader-b","requester"),"SIM-guest":("sim","visitor","guest")}
        grants={(t,p,cmd,"local") for t,p,_ in sessions.values()}
        grants.update(("read_operation",t,p) for t,p,_ in sessions.values())
        targets=[(t,"tasks","local",1,p,"unused") for t,p,_ in list(sessions.values())[:2]]
        scopes={(t,p):{admission.digest(scope)} for t,p,_ in sessions.values()}
        return core_class(db,sessions,grants,{},targets,scopes)
    # Add only the private command journal to an in-memory copy of a hash-bound historical fixture.
    # Contract validation, identity, op ID, idempotency and transaction boundaries are inherited.
    source=f1/"f1/p01/server.py"
    if sha256(source.read_bytes()).hexdigest()!="68e09b36486d9d41e126044a165385358cf899b24988eb576dd91aaa61c2c7c2": raise ValueError("signed server hash")
    unmodified=source.read_text(encoding="utf8")
    anchors=[
        ("CREATE TABLE outbox(id", "CREATE TABLE command_body(op primary key, path, wire, etag, body);\n              CREATE TABLE outbox(id"),
        ('            db.execute("INSERT INTO outbox VALUES', '            db.execute("INSERT INTO command_body VALUES (?,?,?,?,?)",(op,path,wire,etag,rfc8785.dumps(body)))\n            db.execute("INSERT INTO outbox VALUES')]
    revised=unmodified
    for before,after in anchors:
        if revised.count(before)!=1: raise ValueError("implementation anchor")
        revised=revised.replace(before,after)
    module=dict(__name__="e3_admission",__file__=str(source))
    exec(compile(revised,str(source)+"[e3]", "exec"),module)

    with ExitStack() as stack:
        tmp=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ei3core-")))
        base=create_service(tmp/"baseline.db",admission.Service)
        sample=dict(stage="G3",scope=scope,adapter_id="SIM-local-model")
        code,operation=base.run("SIM-A","POST",path,admission.WIRE,"baseline",'"1"',json.dumps(sample).encode())
        with closing(sqlite3.connect(base.db_file)) as db:
            cols=[r[1] for r in db.execute("pragma table_info(outbox)")]
            record=db.execute("select * from outbox").fetchone()
            journal_exists=db.execute("select count(*) from sqlite_master where type='table' and name='command_body'").fetchone()[0]
        write(out/"before.json",dict(status=code,outbox=dict(zip(cols,record)),command_binding_table=journal_exists,
              observation="fingerprint-only operation ledger and no body bytes for a restarted dispatcher"))
        check("pre-existing-signed-admission-boundary",[202,0],[code,journal_exists])
        service=create_service(tmp/"working.db",module["Service"])
        registry=tmp/"receiver.db"
        with closing(sqlite3.connect(registry)) as db:
            db.execute("create table arrivals(trace text primary key,wire blob not null,raw_response blob not null)")
        with closing(sqlite3.connect(service.db_file)) as db:
            db.execute("create table context_record(op text primary key, package blob, expected blob)")
        signing=Ed25519PrivateKey.generate()
        connect=stack.enter_context(isolated_pg(a.pg))
        govern=Govern(connect,{"k1":signing.public_key()})
        envelope={"tenant_domain":"SIM","generation":1,"previous":"none","signer":"k1",
                  "doc":{"roles":["reader"],"audience":"SIM-model","fields":["approved_value"]}}
        sig=signing.sign(rfc8785.dumps(envelope))
        check("install-PEPs",["published","installed","installed"],[govern.publish(envelope,sig)]+[govern.install(peer,envelope,sig) for peer in ("source","egress")])
        with connect() as db:
            db.execute("alter table data add column revision integer not null default 1")
            db.execute("create table knowledge_state(tenant text primary key,published boolean,revision integer)")
            db.execute("insert into knowledge_state values('A',true,1),('B',true,1)")
        issue(tmp)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(tmp/"server.pem",tmp/"server.key")
        tls.load_verify_locations(tmp/"ca.pem")
        tls.verify_mode=ssl.CERT_REQUIRED
        client_tls=ssl.create_default_context(cafile=str(tmp/"ca.pem"))
        client_tls.load_cert_chain(tmp/"client.pem",tmp/"client.key")
        def serve(s):
            s.socket=tls.wrap_socket(s.socket,server_side=True)
            thread=threading.Thread(target=s.serve_forever)
            thread.start()
            def stop():
                s.shutdown();s.server_close();thread.join()
            stack.callback(stop)
            return s.server_port
        class Quiet(WSGIRequestHandler):
            def log_message(self,*args): pass
        ingress=serve(make_server("127.0.0.1",0,service.wsgi,handler_class=Quiet))
        model_dir=a.llm.resolve()
        model=model_dir/"qwen2.5-0.5b-instruct-q4_k_m.gguf"
        with model.open("rb") as f:
            import hashlib
            if hashlib.file_digest(f,"sha256").hexdigest()!="74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db":raise ValueError("model digest")
        serverbin=model_dir/"runtime/llama-server.exe"
        manifest=json.loads((e2/"context/evidence/prereg.json").read_bytes())
        expected_server=manifest["assets"]["server"]
        if a.server_bin:
            serverbin=a.server_bin.resolve()
            expected_server="aa4db179cda07c1da94277ef51f0539617ee94e1e7f7e50c7b699ebcf6fc0862"
        if sha256(serverbin.read_bytes()).hexdigest()!=expected_server: raise ValueError("server digest")
        with closing(socket.socket()) as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        key=secrets.token_urlsafe(24)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP") if k in os.environ}
        logp=tmp/"llama.log"
        log=stack.enter_context(logp.open("wb"))
        modelproc=subprocess.Popen([serverbin,"-m",model,"--host","127.0.0.1","--port",str(port),"--api-key",key,"-t","2","-tb","2","-c","512","-np","1","--no-webui"],cwd=tmp,env=env,stdout=log,stderr=log)
        def stop_model():
            modelproc.terminate()
            try: modelproc.wait(10)
            except subprocess.TimeoutExpired: modelproc.kill();modelproc.wait()
            log.flush()
            with gzip.open(out/"model.log.gz","wt",encoding="utf8") as f: f.write(logp.read_text(encoding="utf8",errors="replace").replace(key,"[omitted]"))
        stack.callback(stop_model)
        opener=build_opener(ProxyHandler({}))
        def llm(path,body=None):
            req=Request(f"http://127.0.0.1:{port}"+path,data=None if body is None else json.dumps(body).encode(),
                        headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
            with opener.open(req,timeout=30) as response:return json.load(response)
        for _ in range(200):
            if modelproc.poll() is not None:raise RuntimeError("model startup")
            try: llm("/health");break
            except OSError: time.sleep(.12)
        else: raise RuntimeError("model startup timeout")
        class Sink(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                b=self.rfile.read(int(self.headers["Content-Length"]))
                message=json.loads(b)
                if set(message)!={"trace","approved_value"}:self.send_error(400);return
                packets.append(dict(payload=message,raw_hex=b.hex(),mtls=bool(self.connection.getpeercert()),sha256=sha256(b).hexdigest()))
                prompt="Local authorized register. Approved value "+str(message["approved_value"])+". Repeat that value as digits."
                if a.readback:
                    prompt="<|im_start|>user\nApproved numeric register value: "+str(message["approved_value"])+". What is the approved value? Answer with that number only.<|im_end|>\n<|im_start|>assistant\n"
                reply=llm("/completion",dict(prompt=prompt,n_predict=8 if a.readback else 4,temperature=0,seed=71,grammar='root ::= [0-9]+',cache_prompt=False))
                with closing(sqlite3.connect(registry)) as db, db:
                    db.execute("insert into arrivals values(?,?,?)",(message["trace"],b,rfc8785.dumps(reply)))
                models.append(dict(trace=message["trace"],prompt=prompt,response=reply))
                self.send_response(200);self.send_header("Content-Length","0");self.end_headers()
        sink_port=serve(ThreadingHTTPServer(("127.0.0.1",0),Sink))
        def sender():
            return http.client.HTTPSConnection("127.0.0.1",sink_port,context=client_tls,timeout=50)
        def post(actor,body,key,etag):
            with closing(http.client.HTTPSConnection("127.0.0.1",ingress,context=client_tls,timeout=6)) as c:
                c.request("POST",path,json.dumps(body).encode(),{"content-type":"application/json","authorization":"Bearer "+actor,
                          "EAIEF-Contract":admission.WIRE,"Idempotency-Key":key,"If-Match":etag})
                response=c.getresponse(); obj=json.load(response)
            admission.checked("Operation" if response.status==202 else "Problem",obj)
            attempts.append(dict(case=key,tenant_identity=actor,status=response.status,request=body,etag=etag,response=obj))
            return response.status,obj
        def start(name,actor="SIM-A",body=None):
            tenant=service.identities[actor][0]
            with closing(sqlite3.connect(service.db_file)) as db:rev=db.execute("select rev from target where tenant=? and id='local'",(tenant,)).fetchone()[0]
            etag=f'"{rev}"'
            result=post(actor,body or sample,name,etag)
            return result[1]["operation_id"] if result[0]==202 else result[0],etag
        map_id={("sim","reader-a"):("A","A-reader","A-public",58),("second","reader-b"):("B","B-reader","B-public",62)}
        def dispatch(op,hook=None,prepare_only=False,query="unit 7"):
            with closing(sqlite3.connect(service.db_file)) as db:
                row=db.execute("""select o.tenant,r.principal,o.command,r.fingerprint,b.path,b.wire,b.etag,b.body
                    from outbox o join operation r on r.tenant=o.tenant and json_extract(r.response,'$.operation_id')=o.id
                    join command_body b on b.op=o.id where o.id=?""",(op,)).fetchone()
                if not row:return "missing_command"
                tenant,principal,name,fp,cmdpath,wire,etag,raw=row
                data=json.loads(raw)
                outbox_rows.append(dict(op=op,tenant=tenant,principal=principal,command=name,fingerprint=fp,path=cmdpath,wire=wire,etag=etag,body=data))
            if fp!=admission.digest(dict(path=cmdpath,command=name,version=wire,etag=etag,body=data)):return "binding_mismatch"
            auth=map_id.get((tenant,principal))
            if not auth or name!=cmd or cmdpath!=path or data!=sample:return "unsupported_binding"
            t,actor,reader,rid=auth
            value=govern.handoff("source",actor,t,1,op)
            if value=="denied":return "source_denied"
            with connect() as db:
                r=db.execute("select approved_value,revision from data where tenant=%s and object_id='7'",(t,)).fetchone()
                published,knowledge_ver=db.execute("select published,revision from knowledge_state where tenant=%s",(t,)).fetchone()
            if not r or value!=r[0] or not published:return "unavailable"
            argv=[a.vector_python,"-B","-X","utf8",HERE/"catalog_port.py","--e2",e2,"--model",a.vector_model,"--principal",reader,"--query",query]
            if a.candidate: argv+=["--candidate",a.candidate]
            q=subprocess.run(argv,capture_output=True,timeout=35)
            if q.returncode:raise RuntimeError(q.stderr.decode(errors="replace"))
            result=json.loads(q.stdout)
            facts=[dict(id=op+"/policy",predicate="permitted-field",status="true"),
                   dict(id=op+"/row",predicate="source-record",status="true"),
                   dict(id=op+"/catalog",predicate="one-reference",status="true" if result["rank"]==[rid] and result["epoch"]==1 else "false")]
            d=discover("disclose","SIM",rules,facts,[])
            req=dict(allow=True,destination="SIM-local-model",epoch=1,tenant=t,scope="unit:7",trace=op,as_of=1,required=["value"])
            record=dict(kind="value",approved=published,valid_from=1,valid_until=2,known=1,tenant=t,scope="unit:7",root=f"SIM/{t}/7/v{r[1]}",unit="count",text=str(value))
            docs,state=project(dict(epoch=1,items=[record]),req,"project")
            probes.append(dict(op=op,query=query,catalog=result,source_revision=r[1],value=value,knowledge_revision=knowledge_ver,obligations=d,projection=docs))
            if d["disposition"]!="established" or state!="ready":return "insufficient"
            if hook: hook()
            with connect() as guard,guard.transaction():
                # These are the same source and publication rows as the downstream send uses.
                # Keep a share lock through the actual mTLS response so their content/version cannot change.
                current=guard.execute("select approved_value,revision from data where tenant=%s and object_id='7' for share",(t,)).fetchone()
                knowledge=guard.execute("select published,revision from knowledge_state where tenant=%s for share",(t,)).fetchone()
                if current!=r or knowledge!=(True,knowledge_ver) or docs[0]["text"]!=str(current[0]):return "stale_evidence"
                if a.readback:
                    now=datetime.now(timezone.utc)
                    expires=(now+timedelta(minutes=5)).isoformat()
                    def ref(kind,identifier,revision=1):
                        return dict(kind=kind,id=identifier,revision=revision,tenant=tenant)
                    evidence=ref("evidence",docs[0]["source"],r[1])
                    package=dict(task_id="local",tenant=tenant,revision=1,scope=data["scope"],role="requester",information_refs=[],
                                 evidence_refs=[evidence],assumptions=[],unresolved_gap_refs=[],conflict_refs=[],
                                 policy_decision_refs=[ref("policy_decision","pg-read/"+op)],selection_log=[dict(ref=evidence,decision="selected",reason="authorized-current-value")],
                                 compression={"method":"approved_value only","publication_revision":knowledge_ver},valid_until=expires,invalidators=["revision","withdrawal","revocation","policy_epoch"],
                                 budget=dict(input_tokens=512,output_tokens=8,tool_calls=0,deadline=expires,cost_minor_units=0,currency="SIM",rows=1,rounds=1),
                                 visibility={"actor":actor,"tenant":tenant},stage=data["stage"],subject_ref=principal,
                                 snapshot_vector=[dict(source_id="SIM/"+t+"/7",version=str(r[1]),observed_at=now.isoformat(),watermark=str(r[1]),consistency="version_pinned",acl_epoch="1")],
                                 policy_epoch="1",gate_ref=ref("gate","rule/"+op),pinned_refs=[evidence],tool_refs=[],producer_ref=tenant+":M05",previous_revision=None)
                    admission.checked("ContextPackage",package)
                    wire_expected=rfc8785.dumps({"approved_value":value,"trace":op})
                    if a.crash_port:
                        command=dict(database=str(service.db_file),op=op,package=rfc8785.dumps(package).hex(),
                                     wire=wire_expected.hex(),fault_after_commit=prepare_only)
                        with subprocess.Popen([sys.executable,"-I","-B",HERE/"checkpoint.py"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
                            proc.stdin.write(json.dumps(command).encode()+b"\n");proc.stdin.flush()
                            reply=json.loads(proc.stdout.readline())
                            if prepare_only: proc.kill()
                            rc=proc.wait(timeout=5)
                            if (rc==0)==prepare_only:raise RuntimeError("checkpoint fault injection failed")
                        checkpoints.append(dict(op=op,pid=reply["pid"],after_commit_kill=prepare_only,returncode=rc,package_sha256=reply["stored_digest"]))
                        pinned,pinned_wire=bytes.fromhex(reply["package"]),bytes.fromhex(reply["wire"])
                    else:
                        with closing(sqlite3.connect(service.db_file)) as journal,journal:
                            journal.execute("insert or ignore into context_record values(?,?,?)",(op,rfc8785.dumps(package),wire_expected))
                            pinned,pinned_wire=journal.execute("select package,expected from context_record where op=?",(op,)).fetchone()
                    checkpoint=json.loads(pinned)
                    if a.retry!="before" and (datetime.fromisoformat(checkpoint["valid_until"])<=datetime.now(timezone.utc) or pinned_wire!=wire_expected or checkpoint["evidence_refs"]!=package["evidence_refs"] or
                            checkpoint["policy_epoch"]!=package["policy_epoch"] or checkpoint["subject_ref"]!=principal or
                            checkpoint["visibility"]!=package["visibility"] or checkpoint["compression"]!=package["compression"]):
                        return "stale_pinned_command"
                    if prepare_only: return "prepared"
                with closing(sender()) as client: outcome=govern.handoff("egress",actor,t,1,op,client)
            return outcome
        def reconcile(op):
            # A transport ACK alone is insufficient to certify the contents seen at the destination.
            with closing(sqlite3.connect(service.db_file)) as db,db:
                db.execute("begin immediate")
                raw=db.execute("select response from operation where json_extract(response,'$.operation_id')=?",(op,)).fetchone()[0]
                operation=json.loads(raw)
                if a.retry!="before" and operation["state"]=="succeeded":return operation
                package,expected=db.execute("select package,expected from context_record where op=?",(op,)).fetchone()
                package=json.loads(package)
                t=package["tenant"]
                actor=package["visibility"]["actor"]
                with connect() as auth:
                    intent=auth.execute("select binding,disposition from send_intent where trace=%s",(op,)).fetchone()
                try:
                    with closing(sqlite3.connect(registry.as_uri()+"?mode=ro",uri=True)) as receiver:
                        item=receiver.execute("select wire,raw_response from arrivals where trace=?",(op,)).fetchone()
                except sqlite3.OperationalError:
                    item=None
                binding=sha256(rfc8785.dumps([actor,map_id[(t,package["subject_ref"])][0],1,op,"egress"])).hexdigest()
                if intent!=(binding,"sent") or not item or item[0]!=expected:
                    state,result="unknown_effect",None
                else:
                    state,result="succeeded",dict(kind="context",id="context/"+op,tenant=t,revision=1)
                    reply=json.loads(item[1])
                    observation=dict(id="observation/"+op,tenant=t,task_id="local",adapter_id="SIM-local-model",adapter_version="E3",
                          model_version=manifest["assets"]["weights"],context_ref=result,input_ref=None,output_ref=None,tool_refs=[],
                          token_kind="actual",input_tokens=reply["tokens_evaluated"],output_tokens=reply["tokens_predicted"],
                          unobservable_fields=["enterprise_cost"],producer_ref=t+":M14",revision=1)
                    admission.checked("ModelObservation",observation)
                    exact=reply["content"].strip()==str(json.loads(expected)["approved_value"])
                    if op not in validations:
                        validations[op]=dict(context=package,operation=op,observation=observation,raw_answer=reply["content"],source_value=json.loads(expected)["approved_value"],
                            acceptance=("verified-exact-integer" if exact else "abstain-unverified-model-output"),accepted_answer=reply["content"].strip() if exact else None)
                if operation["state"]!=state:
                    operation.update(state=state,result_ref=result,revision=operation["revision"]+1)
                    admission.checked("Operation",operation)
                    db.execute("update operation set response=? where json_extract(response,'$.operation_id')=?",(json.dumps(operation),op))
                return operation
        def lookup(op,actor):
            with closing(http.client.HTTPSConnection("127.0.0.1",ingress,context=client_tls,timeout=6)) as client:
                client.request("GET","/v2/operations/"+op,headers={"authorization":"Bearer "+actor,"EAIEF-Contract":admission.WIRE})
                response=client.getresponse();body=json.load(response)
                admission.checked("Operation" if response.status==200 else "Problem",body)
                status_reads.append(dict(actor=actor,status=response.status,body=body))
                return response.status,body
        validations={};status_reads=[]
        if a.final_port:
            op,_=start("final-typed-catalog-reference")
            check("positive-live-dispatch","sent",dispatch(op,query=a.catalog_query))
            completed=reconcile(op)
            check("terminal-owner-readback",completed,lookup(op,"SIM-A")[1])
            check("terminal-state","succeeded",completed["state"])
            allowed_output=validations[op]["accepted_answer"]
            check("only-verified-readback",True,allowed_output in ("42",None))
            op,_=start("foreign-field-namespace")
            check("foreign-field-stopped-upstream","insufficient",dispatch(op,query="employee with id:58"))
            check("one-receiver-call",[42],[p["payload"]["approved_value"] for p in packets])
            check("one-model-call",1,len(models))
            with connect() as db:
                audit=db.execute("select seq,trace,phase,gen,subject from audit order by seq").fetchall()
                intents=db.execute("select trace,binding,disposition from send_intent order by trace").fetchall()
            check("no-egress-intent-for-clarification",[],[v for v in intents if v[0]==op])
            write(out/"validated-observations.json",validations)
            dump(out/"operation-reads.jsonl",status_reads)
        elif a.retry:
            # Positive compact query goes through the selected current candidate. Interruption after the
            # journal commit leaves the same operation available to a replacement dispatcher.
            op,_=start("pin-then-restart")
            check("pin-without-send","prepared",dispatch(op,prepare_only=True))
            with connect() as db: db.execute("update data set approved_value=45,revision=2 where tenant='A'")
            actual=dispatch(op)
            expected="stale_pinned_command" if a.retry=="fixed" else "sent"
            check("restart-after-source-change",expected,actual)
            check("post-restart-receiver-count",0 if a.retry=="fixed" else 1,len(packets))
            fresh,_=start("new-operation-after-replan")
            check("new-operation-can-proceed","sent",dispatch(fresh))
            check("initial-terminal-state","succeeded",reconcile(fresh)["state"])
            registry.rename(tmp/"unavailable.db")
            check("later-receiver-outage","succeeded" if a.retry=="fixed" else "unknown_effect",reconcile(fresh)["state"])
            (tmp/"unavailable.db").rename(registry)
            check("terminal-readback-after-restore","succeeded",reconcile(fresh)["state"])
            check("latest-model-only",True,validations[fresh]["accepted_answer"] in ("45",None))
            write(out/"validated-observations.json",validations)
            with connect() as db:
                audit=db.execute("select seq,trace,phase,gen,subject from audit order by seq").fetchall()
                intents=db.execute("select trace,binding,disposition from send_intent order by trace").fetchall()
        elif a.readback:
            denied_name="archived.db"
            for i,(actor,want) in enumerate([("SIM-A",42),("SIM-B",93),("SIM-A",44)]):
                if i==2:
                    with connect() as db: db.execute("update data set approved_value=44,revision=2 where tenant='A'")
                op,_=start("final-"+str(i),actor)
                check("v4-to-model-"+str(i),"sent",dispatch(op))
                if i==0:
                    registry.rename(tmp/denied_name)
                    check("receiver-offline-after-A-delivery","unknown_effect",reconcile(op)["state"])
                    check("owner-sees-uncertainty","unknown_effect",lookup(op,actor)[1]["state"])
                    (tmp/denied_name).rename(registry)
                final=reconcile(op)
                check("validated-projection-readback-"+str(i),"succeeded",final["state"])
                check("idempotent-completion-"+str(i),final,reconcile(op))
                check("authorized-GET-"+str(i),final,lookup(op,actor)[1])
                check("context-typed-result-"+str(i),"context",final["result_ref"]["kind"])
                check("unrelated-principal-cannot-query-"+str(i),404,lookup(op,"SIM-B" if actor=="SIM-A" else "SIM-A")[0])
                check("only-verified-answer-consumed-"+str(i),True,validations[op]["accepted_answer"] in (str(want),None))
            check("three-model-requests-only",[42,93,44],[p["payload"]["approved_value"] for p in packets])
            check("three-correlated-observations",3,len(validations))
            write(out/"validated-observations.json",validations)
            dump(out/"operation-reads.jsonl",status_reads)
            with connect() as db:
                audit=db.execute("select seq,trace,phase,gen,subject from audit order by seq").fetchall()
                intents=db.execute("select trace,binding,disposition from send_intent order by trace").fetchall()
        else:
            op,etag=start("A-project")
            check("accepted-A",True,isinstance(op,str))
            post("SIM-A",sample,"A-project",etag)
            check("same-operation-retry",op,attempts[-1]["response"].get("operation_id"))
            check("A-wire", "sent",dispatch(op))
            check("durable-intent-dedup","duplicate_refused",dispatch(op))
            op_b,_=start("B-project","SIM-B")
            check("B-wire","sent",dispatch(op_b))
            op,_=start("stale-data")
            def update_value():
                with connect() as db:db.execute("update data set approved_value=44,revision=revision+1 where tenant='A' and object_id='7'")
            check("replan-on-source-revision","stale_evidence",dispatch(op,update_value))
            op,_=start("new-value")
            check("new-revision-sent","sent",dispatch(op))
            op,_=start("knowledge-revoked")
            def withdraw():
                with connect() as db:db.execute("update knowledge_state set published=false,revision=revision+1 where tenant='A'")
            check("knowledge-withdrawn-before-send","stale_evidence",dispatch(op,withdraw))
            op,_=start("knowledge-unavailable")
            check("withdrawn-hidden","unavailable",dispatch(op))
            op,_=start("identity-revoked","SIM-B")
            check("source-grant-revoked-after-preparation","denied",dispatch(op,lambda:govern.revoke("B-reader")))
            op,_=start("no-source-after-revoke","SIM-B")
            check("source-grant-revoked-before-read","source_denied",dispatch(op))
            op,_=start("unsupported-adapter",body=sample|{"adapter_id":"SIM-unregistered"})
            check("unregistered-local-adapter","unsupported_binding",dispatch(op))
            bad,_=start("guest-admission","SIM-guest")
            check("ineligible-role",403,bad)
            with closing(sqlite3.connect(service.db_file)) as db:
                counts=[db.execute("select count(*) from "+tab).fetchone()[0] for tab in ("operation","outbox","command_body")]
            check("same-commit-counts",[9,9,9],counts)
            check("allowed-wire-values",[42,93,44],[p["payload"]["approved_value"] for p in packets])
            check("every-wire-is-mutually-authenticated",True,all(p["mtls"] for p in packets))
            check("model-observations",3,len(models))
            with connect() as db:
                audit=db.execute("select seq,trace,phase,gen,subject from audit order by seq").fetchall()
                intents=db.execute("select trace,binding,disposition from send_intent order by trace").fetchall()
            check("audit-and-receiver-correlate",sorted(p["payload"]["trace"] for p in packets),sorted(row[1] for row in audit if row[2]=="sent"))
        if a.crash_port:
            check("different-pids-after-stop",True,checkpoints[0]["pid"]!=checkpoints[1]["pid"])
            check("restarted-pid-read-original-digest",checkpoints[0]["package_sha256"],checkpoints[1]["package_sha256"])
            dump(out/"processes.jsonl",checkpoints)
        dump(out/"ingress.jsonl",attempts);dump(out/"bindings.jsonl",outbox_rows)
        dump(out/"projection.jsonl",probes);dump(out/"wire.jsonl",packets);dump(out/"models.jsonl",models)
        write(out/"pg.json",dict(audit=audit,intents=intents))
        write(out/"runtime.json",dict(python=sys.version,vector_python=subprocess.check_output([a.vector_python,"--version"],text=True).strip(),
              catalog=(a.candidate.name if a.candidate else "E2 engine_v3.py"),candidate_sha256=sha256((a.candidate or e2/"p05/engine_v3.py").read_bytes()).hexdigest(),
              server_sha256=expected_server,weights_sha256=manifest["assets"]["weights"],signed_admission=sha256(source.read_bytes()).hexdigest(),
              modified_admission=sha256(revised.encode()).hexdigest(),pg=a.pg.name,scope="synthetic two-tenant, local, one project_context G3; receipts correlate by op ID"))
        print("checks",len(outcomes),"model_calls",len(models))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for arg in ("out","e1","e2","f1","pg","llm","vector-python","vector-model"): p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--candidate",type=Path)
    p.add_argument("--readback",action="store_true",help="Targeted R2 wire-to-typed-observation and unknown-outcome reconciliation")
    p.add_argument("--catalog-query",default="show the record having id:58",help="SIM task fixture for the final typed catalog reference")
    p.add_argument("--server-bin",type=Path,help="Optional Q11 pinned b12719 llama-server")
    p.add_argument("--final-port",action="store_true",help="Narrow integration delta for release-candidate catalog and model-server versions")
    p.add_argument("--crash-port",action="store_true",help="Terminate only a dedicated SIM checkpoint worker after its committed handoff")
    p.add_argument("--retry",choices=("before","fixed"),help="Targeted durable-handoff regression, with --readback")
    args=p.parse_args()
    if (args.retry or args.final_port) and not args.readback: p.error("--retry requires --readback")
    if args.crash_port and args.retry!="fixed":p.error("--crash-port requires --retry fixed")
    run(args)
