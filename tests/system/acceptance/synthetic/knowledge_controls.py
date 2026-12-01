"""Exercise ordinary scoped knowledge publication, withdrawal and restore on independent SIM consumers."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import json
import rfc8785
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/knowledge")]
from authority_fixture import NativeKnowledge, SCOPE
from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection

def main(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def compare(case,name,actual,expected):
        checks.append(dict(case=case,test=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected: raise AssertionError(checks[-1])
    def denies(case,name,operation):
        try: operation()
        except (PermissionError,ValueError): denied=True
        else: denied=False
        compare(case,name,denied,True)
    with TemporaryDirectory(prefix="eaief-knowledge-lifecycle-") as scratch:
        work=Path(scratch)
        authority=NativeKnowledge(work)
        with closing(sqlite3.connect(authority.auth)) as source,source:
            source.executescript((ROOT/"src/eaief/knowledge/invalidation/retention.sql").read_text("utf8"))
        consumers={name:work/(name+".sqlite") for name in ("search","workflow-cache")}
        for n,p in consumers.items():initialize_projection(n,p)
        for case_id in ("AC15","AC16","AC11"):
            for suffix in "PNR":
                case="T-"+case_id+"-"+suffix
                key="Synthetic low-risk shift rule "+case
                clock=[10]
                def service(role,tenant="tenant-A"):
                    return authority.service(inputs,role,tenant,clock=lambda:clock[0])
                def cache(role,tenant="tenant-A"):
                    return KnowledgeConsumers(service(role,tenant),consumers)
                def publish(tenant):
                    author=service("author",tenant)
                    with closing(sqlite3.connect(authority.state)) as state:
                        row=state.execute("SELECT revision FROM epochs WHERE tenant=?",(tenant,)).fetchone()
                    epoch=row[0] if row is not None else 1
                    doc,raw,val,app=authority.content(tenant,key,1,epoch=epoch,text=tenant+" approved synthetic shift rule "+case)
                    compare(case,tenant+" candidate revision",author.feedback(doc,raw),2)
                    reader=service("reader",tenant)
                    denies(case,tenant+" candidate is unavailable to ordinary reader",lambda:reader.read(key,1,SCOPE))
                    compare(case,tenant+" independent verifier",service("verifier",tenant).transition(key,1,2,"verified",proof_ref=val),3)
                    denies(case,tenant+" decision pending blocks publication",lambda:service("publisher",tenant).transition(key,1,3,"active"))
                    compare(case,tenant+" SIM approval accepted",service("business_approver",tenant).transition(key,1,3,"accepted",proof_ref=app),4)
                    compare(case,tenant+" approved knowledge active",service("publisher",tenant).transition(key,1,4,"active"),5)
                    compare(case,tenant+" active bytes",reader.read(key,1,SCOPE).decode(),raw.decode())
                    return raw
                first=publish("tenant-A")
                other=publish("tenant-B")
                for name in consumers:
                    for tenant,raw in (("tenant-A",first),("tenant-B",other)):
                        reader=cache("reader",tenant)
                        compare(case,tenant+" "+name+" current source digest",reader.cache(name,key,1,SCOPE),sha256(raw).hexdigest())
                        compare(case,tenant+" "+name+" own scoped bytes",reader.read(name,key,1,SCOPE).decode(),raw.decode())
                if case_id=="AC15":
                    reader=cache("reader");task="case-task/"+case
                    compare(case,"task consumes an authorized source-bound knowledge revision",reader.read_for_task("workflow-cache",task,key,1,SCOPE).decode(),first.decode())
                    compare(case,"original task requirements currently satisfied",reader.recheck_task(task)["status"],"current")
                if case_id=="AC16":
                    orders={mode:"SIM/"+key+"/"+mode for mode in ("hold","inspect","release")}
                    with closing(sqlite3.connect(authority.auth)) as source,source:
                        source.executemany("INSERT INTO retention_order VALUES(?,?,?,?,?,?,?,?,?,1)",
                            [("tenant-A",key,1,rfc8785.dumps(SCOPE),"custodian",mode,ref,1,25) for mode,ref in orders.items()])
                    inspector=cache("security")
                    receipt=inspector.disclosures("search",key,1,SCOPE)
                    prior,=receipt["receipts"]
                    compare(case,"registered disclosure to known recipient before withdrawal",
                        [receipt["scope"],prior["recipient"],prior["principal"],prior["received_at"],prior["body_sha256"]],
                        [list(SCOPE),"search","reader",10,sha256(first).hexdigest()])
                    denies(case,"ordinary reader cannot list prior disclosure",lambda:cache("reader").disclosures("search",key,1,SCOPE))
                    denies(case,"unapproved purpose blocked before recipient write",lambda:cache("reader").cache("search",key,1,("local-domain","SIM","other")))
                    vault=cache("custodian")
                    compare(case,"legal hold under independent scoped order",vault.hold(key,1,SCOPE,order_ref=orders["hold"],reason="synthetic custodian review"),
                            "sha256:"+sha256(first).hexdigest())
                    clock[0]=11
                backup=work/("backup-"+case+".sqlite")
                shutil.copyfile(consumers["search"],backup)
                compare(case,"withdraw current publication",service("security").transition(key,1,5,"revoked",reason="SIM shift rule retired"),6)
                for name in consumers:
                    denies(case,name+" current read stops at withdrawal",lambda:cache("reader").read(name,key,1,SCOPE))
                events=cache("security").invalidate(key,1)
                if case_id=="AC15":
                    with closing(sqlite3.connect(authority.state.resolve().as_uri()+"?mode=ro",uri=True)) as observer:
                        status=observer.execute("SELECT status FROM task_dependencies WHERE tenant='tenant-A' AND task=?",(task,)).fetchone()[0]
                    compare(case,"withdrawal marks affected task for re-evaluation",status,"needs_recheck")
                    compare(case,"restart re-evaluates affected task and lists unavailable exact source",cache("reader").recheck_task(task),
                        dict(task=task,status="blocked",unavailable=[dict(consumer="workflow-cache",knowledge_id=key,revision=1)]))
                compare(case,"native clear results",[(k,v["status"],v["rows_removed"]) for k,v in events.items()],
                        [(k,"cleared",1) for k in consumers])
                compare(case,"reopened prior backup admits zero withdrawn rows for this record",
                        cache("reader").restore("search",backup),0)
                denies(case,"old snapshot remains unavailable",lambda:cache("reader").read("search",key,1,SCOPE))
                compare(case,"neighbor's authorized read after restore",cache("reader","tenant-B").read("search",key,1,SCOPE).decode(),other.decode())
                with closing(sqlite3.connect(consumers["search"].as_uri()+"?mode=ro",uri=True)) as db:
                    native=db.execute("SELECT tenant,body FROM projection WHERE knowledge_id=? ORDER BY tenant",(key,)).fetchall()
                compare(case,"independent native source after restore",[(t,b.decode()) for t,b in native],[("tenant-B",other.decode())])
                compare(case,"authority has retained withdrawal state",cache("security").impact(key,1)["state"],"revoked")
                if case_id=="AC16":
                    denies(case,"source withdrawal stops any new recipient delivery",lambda:cache("reader").cache("search",key,1,SCOPE))
                    compare(case,"withdrawal and restore preserve only prior receipt",inspector.disclosures("search",key,1,SCOPE),receipt)
                    with closing(sqlite3.connect(consumers["search"].as_uri()+"?mode=ro",uri=True)) as observer:
                        origin=observer.execute("SELECT body_sha256,received_at,scope FROM disclosures WHERE tenant='tenant-A' AND knowledge_id=?",(key,)).fetchall()
                    compare(case,"independent recipient confirms the previously delivered digest/time/purpose",
                        [(h,at,json.loads(scope)) for h,at,scope in origin],[(sha256(first).hexdigest(),10,list(SCOPE))])
                    denies(case,"legal hold does not reopen ordinary access",lambda:cache("reader").inspect_hold(key,1,SCOPE,order_ref=orders["inspect"]))
                    compare(case,"custodian can inspect previously held bytes",sha256(vault.inspect_hold(key,1,SCOPE,order_ref=orders["inspect"])).hexdigest(),sha256(first).hexdigest())
                    vault.release_hold(key,1,SCOPE,order_ref=orders["release"],reason="retention review ended")
                    denies(case,"released hold no longer yields bytes",lambda:vault.inspect_hold(key,1,SCOPE,order_ref=orders["inspect"]))
                    with closing(sqlite3.connect(vault.vault.as_uri()+"?mode=ro",uri=True)) as observer:
                        result=observer.execute("SELECT body IS NULL FROM held WHERE tenant='tenant-A' AND knowledge_id=?",(key,)).fetchone()
                    compare(case,"recipient cleanup plus explicit custodial release leave metadata only",list(result),[1])
                clock[0]=26
                denies(case,"document expiry prevents new use in the independent tenant",lambda:cache("reader","tenant-B").read("search",key,1,SCOPE))
    with (out/"checks.json").open("x",encoding="utf8") as f:json.dump(checks,f,ensure_ascii=False,indent=2)
    print(len(checks),"synthetic knowledge controls")
if __name__=="__main__": main(*(Path(v).resolve() for v in sys.argv[1:]))
