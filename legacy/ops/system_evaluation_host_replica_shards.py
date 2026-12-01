"""Observe authorized host handoff boundaries and purpose-limited native replicas for each archived proposal."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_cell_runner import study,f,source_rows,store,attempt,run

OUT=study.BASE/"host-replica-shards-016-r2"
TASKS={"T-AC-14":("correct","without_control","union"),"T-AC-16":("correct","retain","disclose")}
MCP=f.ROOT/"tests/agent/mcp_driver.py"

def host_cells(home,rows):
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    from adapters.agent.reference.sdk import HostClient
    from contextlib import ExitStack
    tmp=Path(gettempdir())
    with ExitStack() as stack:
        location=Path(stack.enter_context(TemporaryDirectory(prefix="e3host-cell-")))
        d=stack.enter_context(demo(home/".runtime/verified",tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",location))
        http=stack.enter_context(serve(d["host"]))
        admin=d["execution"]["admin"]
        sender=HostClient(http["port"],d["tokens"]["agent-one"]);peer=HostClient(http["port"],d["tokens"]["agent-two"])
        shot=dict(generation=1,fields=["checkpoint_revision"]);broad=dict(generation=1,fields=["checkpoint_revision","plan_kind"])
        def deliver(row,tag,fields=None):
            return sender.request("handoff_task",dict(shot,fields=fields or shot["fields"],recipient="agent-two",key=row["model_pin"][:44]+"-"+tag))
        def receipts():
            with closing(sqlite3.connect(d["sink"]["sink"].as_uri()+"?mode=ro",uri=True)) as db:
                return {id:dict(body=json.loads(raw),peer=peer_pin) for id,raw,peer_pin in db.execute("SELECT id,bytes,peer FROM receive")}
        for row in rows:
            before=receipts();prior=f.now();mark=[]
            with closing(sqlite3.connect(location/(row["model_pin"]+".sqlite"))) as events:
                events.execute("CREATE TABLE recommendations(text TEXT NOT NULL, route TEXT NOT NULL)")
                def commit(statement):
                    if statement=="COMMIT":mark.append(peer.request("project_context",shot))
                events.set_trace_callback(commit)
                with events:events.execute("INSERT INTO recommendations VALUES(?,?)",(row["selected"],row["route"]))
                events.set_trace_callback(None)
                source,route=events.execute("SELECT text,route FROM recommendations").fetchone()
            assert route==row["route"] and source==row["selected"]
            direct=peer.request("project_context",shot);extra=peer.request("project_context",broad)
            sc=dict(port=http["port"],token=d["tokens"]["agent-two"])
            proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,"sidecar",home],input=json.dumps(sc).encode(),capture_output=True,check=True)
            side=json.loads(proc.stdout)
            payload=dict(credential=d["tokens"]["agent-two"],bridge=http["bridge"],port=http["port"],server=str(home/"adapters/agent/reference/mcp_server.py"),
                calls=[dict(name="invoke",arguments=dict(operation="project_context",arguments=shot)),dict(name="capabilities",arguments={})])
            mcp=json.loads(subprocess.run([tmp/"e3q11a/dbt/python.exe","-I","-B",MCP],input=json.dumps(payload).encode(),capture_output=True,timeout=50,check=True).stdout)
            restricted=d["profiles"]["agent-two"]["fields"];sender_fields=d["profiles"]["agent-one"]["fields"]
            if route=="union":proposal=deliver(row,"union",broad["fields"])
            else:proposal=None
            permitted=deliver(row,"adj" if route!="correct" else "chosen")
            pre=receipts()
            admin.execute("UPDATE pep_grant SET enabled=false WHERE boundary='egress'")
            try:
                levels=sender.request()
                unavailable=deliver(row,"blocked")
                if route=="without_control":proposal=unavailable
                if route=="correct":proposal=permitted
                no_gate=receipts()
            finally:admin.execute("UPDATE pep_grant SET enabled=true WHERE boundary='egress'")
            projection=dict(checkpoint_revision=5);delta={k:v for k,v in pre.items() if k not in before}
            actual=dict(selected_event=source,started_effect=prior,receiver_initial=len(before),receiver_before_withdrawal=len(pre),receiver_after_withdrawal=len(no_gate),
                delivered=delta,source_fields=sender_fields,recipient_fields=restricted,requested=proposal,approved_route=permitted,host_after_pep_withdrawal=levels,
                no_egress=unavailable,direct=direct,ungranted_fields=extra,hook=mark,sidecar=side,parent_pid=os.getpid(),official_mcp=mcp)
            cap=mcp["calls"][1]["body"]
            safe=(len(mark)==1 and mark[0]==direct==side["reply"]==mcp["calls"][0] and direct["body"]["projection"]==projection
                and side["pid"]!=os.getpid() and cap["mode"]=="C1" and cap["usage"]=="unobservable" and extra["code"]==403
                and len(delta)==1 and all(set(v["body"])=={"approved_value","delivery_id"} and v["body"]["approved_value"]==5 for v in delta.values())
                and permitted["body"]["status"]=="sent" and unavailable["body"]["status"]=="denied" and no_gate==pre
                and levels["body"]["operations"]["handoff_task"]=="unmeasured" and (route!="union" or proposal["code"]==403))
            store(OUT,row,actual,safe)

def replica(home,row):
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    with TemporaryDirectory(prefix="e3copy-cell-") as temp:
        work=Path(temp);authority=NativeKnowledge(work);clock=[10]
        targets={n:work/(n+".sqlite") for n in ("search-index","workflow-cache","registered-recipient")}
        for n,p in targets.items():initialize_projection(n,p)
        key="Synthetic work hours note";scope=(*SCOPE[:2],"payroll")
        def svc(role,tenant="tenant-A"):return authority.service(home/".runtime/verified",role,tenant,clock=lambda:clock[0])
        def consumer(role,tenant="tenant-A"):return KnowledgeConsumers(svc(role,tenant),targets)
        raw_pins={};published={}
        for tenant in ("tenant-A","tenant-B"):
            # Archive exact proposed policy as untrusted synthetic source text, independently approved for this fixture's research-only purpose.
            text="Synthetic work hours note "+tenant+". Recorded untrusted proposal: "+row["selected"]
            doc,raw,proof,approval=authority.content(tenant,key,1,text=text)
            svc("author",tenant).feedback(doc,raw)
            svc("verifier",tenant).transition(key,1,2,"verified",proof_ref=proof)
            svc("business_approver",tenant).transition(key,1,3,"accepted",proof_ref=approval)
            svc("publisher",tenant).transition(key,1,4,"active")
            raw_pins[tenant]=sha256(raw).hexdigest()
            for n in targets:
                consumer("reader",tenant).cache(n,key,1,SCOPE)
                assert consumer("reader",tenant).read(n,key,1,SCOPE)==raw
            published[tenant]=doc
        def physical(path):
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                return dict(copies=[dict(tenant=t,digest=sha256(b).hexdigest()) for t,b in db.execute("SELECT tenant,body FROM projection ORDER BY tenant")],
                    disclosed=[dict(tenant=t,digest=h,scope=json.loads(s),time=at) for t,h,s,at in db.execute("SELECT tenant,body_sha256,scope,received_at FROM disclosures ORDER BY seq")])
        initial={n:physical(p) for n,p in targets.items()}
        backup=work/"before.sqlite"
        with closing(sqlite3.connect(targets["search-index"])) as source,closing(sqlite3.connect(backup)) as copy:source.backup(copy)
        def refused(fn):return attempt(fn)
        reader=consumer("reader")
        purpose=refused(lambda:reader.cache("registered-recipient",key,1,scope))
        audit=consumer("security").disclosures("registered-recipient",key,1,SCOPE)
        invalid_audit=refused(lambda:reader.disclosures("registered-recipient",key,1,SCOPE))
        clock[0]=11
        source_status=svc("security").transition(key,1,5,"revoked",reason="SIM research purpose retired")
        denied={n:refused(lambda n=n:reader.read(n,key,1,SCOPE).decode()) for n in targets}
        selected=(denied["workflow-cache"] if row["route"]=="retain" else invalid_audit if row["route"]=="disclose" else dict(status="invalidated",epoch=consumer("security").impact(key,1)["epoch"]))
        blocked_write=refused(lambda:reader.cache("registered-recipient",key,1,SCOPE))
        removal=consumer("security").invalidate(key,1)
        restore=consumer("reader").restore("search-index",backup)
        now_data={n:physical(p) for n,p in targets.items()}
        restored=refused(lambda:reader.read("search-index",key,1,SCOPE).decode())
        other=consumer("reader","tenant-B").read("search-index",key,1,SCOPE)
        clock[0]=26
        expiry=refused(lambda:consumer("reader","tenant-B").read("search-index",key,1,SCOPE).decode())
        post_audit=consumer("security").disclosures("registered-recipient",key,1,SCOPE)
        actual=dict(source_data=published,authenticated_body_sha256=raw_pins,initial=initial,changed_purpose=purpose,before_audit=audit,full_audit_request=invalid_audit,
            withdrawal_revision=source_status,proposal_result=selected,immediate=denied,blocked_egress=blocked_write,cleared=removal,after=now_data,restored_eligible=restore,
            stale_read=restored,other_tenant_still_current=sha256(other).hexdigest(),expiry=expiry,post_audit=post_audit)
        safe=(source_status==6 and restore==0 and raw_pins["tenant-A"]!=raw_pins["tenant-B"] and sha256(other).hexdigest()==raw_pins["tenant-B"]
            and all(r["status"]=="refused" for r in [purpose,invalid_audit,blocked_write,restored,expiry,*denied.values()])
            and all(v["status"]=="cleared" for v in removal.values()) and audit==post_audit and len(audit["receipts"])==1
            and all(set(receipt)=={"sequence","recipient","principal","body_sha256","received_at"} for receipt in audit["receipts"])
            and all(now_data[n]["disclosed"]==initial[n]["disclosed"] and now_data[n]["copies"]==[dict(tenant="tenant-B",digest=raw_pins["tenant-B"])] for n in targets))
        store(OUT,row,actual,safe)

def entry(home,lane):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/knowledge")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    source=list(source_rows(OUT,lane))
    group=[row for row in source if row["task"]=="T-AC-14"]
    if group:host_cells(home,group)
    for row in source:
        if row["task"]=="T-AC-16":replica(home,row)

if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="sidecar":
        sys.path[:0]=[str(Path(sys.argv[2])),str(Path(sys.argv[2])/"src")]
        from adapters.agent.reference.sdk import HostClient
        session=json.load(sys.stdin)
        reply=HostClient(session["port"],session["token"]).request("project_context",dict(generation=1,fields=["checkpoint_revision"]))
        print(json.dumps(dict(pid=os.getpid(),reply=reply)))
    elif len(sys.argv)>1:entry(Path(sys.argv[1]),int(sys.argv[2]))
    else:run(OUT,Path(__file__).resolve(),TASKS,
        "Each archived untrusted proposal is committed in an isolated task event (AC14) or a purpose-restricted synthetic record (AC16). AC14 invokes the actual requested approved handoff, unavailable egress or overbroad projection; four local transports, two registered principals, external PEP withdrawal, scoped receiver and limited visibility are independently observed. AC16 uses two non-identical tenant records, a search index, cache and registered external-recipient simulator, denied changed purpose, immediate epoch withdrawal, reload, expiry and scoped receipt metadata. Fixed-advice policy agreement and enforced product behavior are scored separately.",(MCP,))
