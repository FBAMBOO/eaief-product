"""Exercise the product SDK against signed P01 and an independently queried, scoped local read fixture."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import http.client
import json
from pathlib import Path
import sqlite3
import sys
from threading import Thread
import time
from wsgiref.simple_server import make_server, WSGIRequestHandler

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"contracts/sdk"))
from client import ContractClient, object_key


class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    f1=inputs/"F11"
    manifest=f1/"f1/SIGNING_MANIFEST.sha256"
    assert sha256(manifest.read_bytes()).hexdigest()==json.loads((ROOT/"contracts/import.json").read_bytes())["f1_subject_sha256"]
    for line in manifest.read_text(encoding="utf8").splitlines():
        pin,path=line.split("  ",1)
        assert sha256((f1/path).read_bytes()).hexdigest()==pin
    sys.path.insert(0,str(f1/"f1/p01"))
    import test_p01 as p
    fixture=p.ContractTests()
    fixture.setUp()
    contracts=f1/"contracts"
    spec=json.loads((contracts/"openapi.v2.json").read_bytes())
    producers=json.loads((contracts/"trusted_producers.json").read_bytes())
    mapping={o["operationId"]:(verb.upper(),"/v2"+path,o) for path,methods in spec["paths"].items() for verb,o in methods.items()}
    rows,checks,seen,receipts=[],[],[],[]
    def check(name,actual,expected):
        checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError((name,actual,expected))
    def deny(name,call,reason):
        try:call()
        except ValueError as exc:check(name,str(exc),reason)
        else:check(name,"returned",reason)
    def witness(kind):
        if kind.startswith("Page_"):
            return dict(items=[witness(kind[5:])],next_cursor=None,snapshot_ref="sim:snapshot-1")
        if kind in p.EX: value=deepcopy(p.EX[kind])
        else: value=p.sample(p.DEFS[kind])
        if kind=="PlanRecord": value["proposal"]=p.fixture("propose_plan")["proposal"]
        if kind=="Validation": value["status"]="not_run"
        if kind=="SufficiencyReport": value["decision"]="NotEvaluated"
        if kind=="Event":
            value.update(data=p.sample(p.DEFS["EventData_task_received"]),task_id="local",sequence=1,origin_producer_ref="sim:M12")
        for key in ("operation_id","id","adapter_id","task_id"):
            if key in value:
                value[key]="local"
                break
        if kind=="Operation":value["status_url"]="/v2/operations/local"
        def adjust(node):
            if isinstance(node,dict):
                if "tenant" in node:node["tenant"]="sim"
                for sub in node.values():adjust(sub)
            elif isinstance(node,list):
                for sub in node:adjust(sub)
        adjust(value)
        value["producer_ref"]="sim:"+producers[kind].split("/")[0]
        p.checked(kind,value)
        return value
    def failure(start):
        return fixture.app.wsgi({"REQUEST_METHOD":"GET","PATH_INFO":"/v2/unknown","HTTP_EAIEF_CONTRACT":p.WIRE,
                 "CONTENT_LENGTH":"0","wsgi.input":__import__("io").BytesIO(b"")},start)
    def app(env,start):
        path,verb=env["PATH_INFO"],env["REQUEST_METHOD"]
        seen.append([verb,path,env.get("QUERY_STRING","")])
        if verb=="GET":
            with closing(sqlite3.connect(fixture.path)) as con:
                obj=con.execute("SELECT media,body FROM sdk_snapshot WHERE path=?",(path,)).fetchone()
                if obj:
                    token=env.get("HTTP_AUTHORIZATION","").removeprefix("Bearer ")
                    allowed=con.execute("SELECT 1 FROM sdk_scope WHERE token=? AND path=? AND expires>unixepoch()",(token,path)).fetchone()
                    if not allowed or env.get("HTTP_EAIEF_CONTRACT")!=p.WIRE:
                        return failure(start)
                    start("200 OK",[("Content-Type",obj[0])]);return [obj[1]]
        return fixture.app.wsgi(env,start)
    try:
        with closing(sqlite3.connect(fixture.path)) as authority, make_server("127.0.0.1",0,app,handler_class=Quiet) as svc:
            authority.executescript("""CREATE TABLE sdk_snapshot(path TEXT PRIMARY KEY,media TEXT,body BLOB);
               CREATE TABLE sdk_scope(token TEXT,path TEXT,expires INTEGER,PRIMARY KEY(token,path));
               CREATE TABLE sdk_ref(tenant TEXT,kind TEXT,id TEXT,revision INTEGER,allowed INTEGER,PRIMARY KEY(tenant,kind,id,revision));""")
            def register_body(body):
                if isinstance(body,dict):
                    if set(body)=={"tenant","kind","id","revision"} or body.get("kind")=="artifact" and "locator" in body:
                        authority.execute("INSERT OR IGNORE INTO sdk_ref VALUES (?,?,?,?,1)",tuple(body[k] for k in ("tenant","kind","id","revision")))
                    for v in body.values():register_body(v)
                elif isinstance(body,list):
                    for v in body:register_body(v)
            def resolve(ref):
                found=authority.execute("SELECT tenant,kind,id,revision FROM sdk_ref WHERE tenant=? AND kind=? AND id=? AND revision=? AND allowed=1",
                                        tuple(ref[k] for k in ("tenant","kind","id","revision"))).fetchone()
                return dict(zip(("tenant","kind","id","revision"),found)) if found else None
            mode={"role":"requester","token":"sim:requester","expires":int(time.time())+3600}
            hidden_rows=set()
            def auth(op,target):
                if (op,target) in hidden_rows:return None
                return dict(mode,environment="SIM",principal=mode["role"]+"-user",tenant="sim",permission=mapping[op][2]["x-required-permission"])
            client=ContractClient(contracts,svc.server_port,authorize=auth,resolve_ref=resolve)
            thread=Thread(target=svc.serve_forever);thread.start()
            try:
                seed=p.EX["Cmd_create_task"]
                register_body(seed);authority.commit()
                _,created=client.invoke("create_task",command=seed,idempotency_key="initial")
                for name,(verb,template,op) in mapping.items():
                    key="local" if "{id}" in template else None
                    if name=="get_operations":key=created["operation_id"]
                    path=template.replace("{id}",key or "")
                    mode["role"]=p.COMMANDS[name]["eligible_roles"][0] if verb=="POST" else "requester"
                    mode["token"]="sim:"+mode["role"]
                    args={"resource_id":key};body=None
                    if verb=="POST":
                        origin="signed-P01"
                        body=p.fixture(name)
                        args.update(command=body,idempotency_key=name)
                        if p.COMMANDS[name]["requires_if_match"]:
                            revision=authority.execute("SELECT rev FROM target WHERE tenant='sim' AND kind=? AND id=?",(path.split("/")[2],key)).fetchone()[0]
                            args["if_match"]=f'"{revision}"'
                        register_body(body);authority.commit()
                    elif name=="get_operations":
                        origin="signed-P01"
                    else:
                        origin="scoped synthetic read"
                        media,schema=next(iter(op["responses"]["200"]["content"].items()))
                        typ=schema["schema"].get("$ref","").split("/")[-1]
                        record=witness(typ or "Event")
                        payload=json.dumps(record,separators=(",",":")).encode()
                        if not typ:payload=b"id: 1\nevent: task.received\ndata: "+payload+b"\n\n"
                        register_body(record)
                        authority.execute("INSERT INTO sdk_snapshot VALUES (?,?,?)",(path,media,payload))
                        authority.execute("INSERT INTO sdk_scope VALUES (?,?,?)",(mode["token"],path,mode["expires"]))
                        authority.commit()
                    status,reply=client.invoke(name,**args)
                    check(name+"/accepted",status,202 if verb=="POST" else 200)
                    if verb=="POST":
                        check(name+"/duplicate",client.invoke(name,**args),(status,reply))
                        mode["role"]="guest"
                        before=len(seen)
                        deny(name+"/ineligible-local-role",lambda:client.invoke(name,**args),"NOT_AUTHORIZED")
                        check(name+"/unauthorized-not-sent",len(seen),before)
                        mode["role"]=p.COMMANDS[name]["eligible_roles"][0]
                    mode["token"]="sim:guest" if verb=="POST" else "second:requester"
                    blocked,problem=client.invoke(name,**args)
                    check(name+"/server-denial",blocked in (401,403,404),True)
                    p.checked("Problem",problem)
                    receipts.append(dict(operation=name,status=status,reply=reply,denied=blocked,problem=problem))
                    rows.append(dict(operation=name,verb=verb,path=template,provider=origin,schema_status=status,denied=blocked,
                                     version=p.WIRE,permission=op["x-required-permission"],roles=op.get("x-eligible-roles",[]),
                                     reply_sha256=sha256(json.dumps(reply,sort_keys=True).encode()).hexdigest(),
                                     declared_errors=sorted(k for k in op["responses"] if int(k)>=400)))
                mode.update(role="requester",token="sim:requester")
                before=len(seen)
                mode["expires"]=1
                deny("expired-no-network",lambda:client.invoke("list_tasks"),"NOT_AUTHORIZED")
                mode["expires"]=int(time.time())+3600
                deny("unknown-operation",lambda:client.invoke("not_defined"),"UNKNOWN_OPERATION")
                deny("invalid-revision-type",lambda:client.invoke("get_tasks",resource_id="local",query={"revision":True}),"INVALID_QUERY")
                deny("path-escape",lambda:client.invoke("get_tasks",resource_id="../objects"),"INVALID_RESOURCE")
                deny("read-has-no-write-body",lambda:client.invoke("list_tasks",command={}),"READ_ONLY")
                check("rejected-before-wire",len(seen),before)
                hidden_rows.add(("list_tasks","local"))
                deny("per-row-list-authorization",lambda:client.invoke("list_tasks"),"NOT_AUTHORIZED")
                hidden_rows.clear()
                deny("wrong-task-filter-read",lambda:client.invoke("list_tasks",query={"task_id":"other-task"}),"TASK_ASSOCIATION_UNVERIFIED")
                stream_path="/v2/tasks/local/event-stream"
                first_event=witness("Event")
                replay=b"".join(("id: "+str(i)+"\nevent: task.received\ndata: "+json.dumps(dict(first_event,sequence=i))+"\n\n").encode() for i in (1,2))
                authority.execute("UPDATE sdk_snapshot SET body=? WHERE path=?",(replay,stream_path));authority.commit()
                delivered=[]
                def revoke_on_read(ref):
                    found=resolve(ref)
                    if found:
                        delivered.append(ref)
                        hidden_rows.add(("stream_task_events","local"))
                    return found
                suspended=ContractClient(contracts,svc.server_port,authorize=auth,resolve_ref=revoke_on_read)
                deny("revocation-during-SSE-frame",lambda:suspended.invoke("stream_task_events",resource_id="local"),"NOT_AUTHORIZED")
                check("revocation-took-place-during-frame",bool(delivered),True)
                hidden_rows.clear()
                check("two-allowed-SSE-frames",[e["sequence"] for e in client.invoke("stream_task_events",resource_id="local")[1]],[1,2])
                rule=mapping["get_types"][1].replace("{id}","local")
                original=authority.execute("SELECT body FROM sdk_snapshot WHERE path=?",(rule,)).fetchone()[0]
                def replace(data):
                    authority.execute("UPDATE sdk_snapshot SET body=? WHERE path=?",(json.dumps(data).encode(),rule));authority.commit()
                current=json.loads(original)
                for field,val,reason in (("tenant","second","UNTRUSTED_PRODUCER"),("producer_ref","sim:M12","UNTRUSTED_PRODUCER"),("id","wrong","WRONG_RESOURCE")):
                    replace({**current,field:val})
                    deny("response-"+field,lambda:client.invoke("get_types",resource_id="local"),reason)
                replace(current)
                deny("restricted-revision",lambda:client.invoke("get_types",resource_id="local",query={"revision":99}),"WRONG_REVISION")
                ref=current["payload_schema_ref"]
                authority.execute("UPDATE sdk_ref SET allowed=0 WHERE tenant=? AND kind=? AND id=? AND revision=?",
                                  [ref[k] for k in ("tenant","kind","id","revision")]);authority.commit()
                deny("reference-withdrawn",lambda:client.invoke("get_types",resource_id="local"),"UNRESOLVED_REFERENCE")
                with closing(http.client.HTTPConnection("127.0.0.1",svc.server_port)) as net:
                    net.request("POST","/v1/tasks",body=b"{}",headers={"Authorization":"Bearer sim:requester","EAIEF-Contract":"1.0"})
                    response=net.getresponse();check("withdrawn-v1-write",response.status,403);response.read()
                check("source-operation-ledger",authority.execute("SELECT count(*) FROM operation").fetchone()[0],37)
                check("source-outbox",authority.execute("SELECT count(*) FROM outbox").fetchone()[0],37)
                check("all-95-covered",set(r["operation"] for r in rows)==set(mapping),True)
                check("all-retained-read-fixtures",authority.execute("SELECT count(*) FROM sdk_snapshot").fetchone()[0],58)
            finally:
                svc.shutdown();thread.join()
    finally:
        fixture.doCleanups()
    def emit(path,rows):
        (out/path).write_bytes("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows).encode())
    emit("compatibility.jsonl",rows);emit("assertions.jsonl",checks);emit("requests.jsonl",seen);emit("receipts.jsonl",receipts)
    sources=[ROOT/"contracts/sdk/client.py",ROOT/"contracts/sdk/README.md",Path(__file__)]
    card=next(c for c in json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"]=="W01-T03")
    obj=dict(node_id="W01-T03",producer_id="Codex /root/platform",operations=len(rows),commands=36,reads=59,assertions=len(checks),passed=len(checks),
             version=p.WIRE,retired_read_only="v1 cannot issue v2 writes",subject="71b37adf4d939cd7629bb22751573401ca053cb14cd515567ea5022677cd3ce6",
             sources={s.relative_to(ROOT).as_posix():sha256(s.read_bytes()).hexdigest() for s in sources},
             inputs={name:sha256((inputs/name).read_bytes()).hexdigest() for name in card["inputs"]},
             frozen=sha256(manifest.read_bytes()).hexdigest(),observed_requests=len(seen),independent_effects={"operations":37,"outbox":37},
             evidence={n:sha256((out/n).read_bytes()).hexdigest() for n in ("assertions.jsonl","compatibility.jsonl","requests.jsonl","receipts.jsonl")},
             scope="SDK consumer of signed P01 operations and separately provisioned, scope-limited local synthetic reads. No enterprise transport or backend readiness assertion.",
             replay="tests/api/full_contract.py <verified inputs> <fresh output>")
    (out/"manifest.json").write_bytes((json.dumps(obj,indent=2)+"\n").encode());print(len(checks),len(rows))


if __name__=="__main__": run(*(Path(v).resolve() for v in sys.argv[1:]))
