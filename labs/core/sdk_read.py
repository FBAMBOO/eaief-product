"""Generate a two-operation client from the signed OpenAPI and observe live state on a second connection."""
from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import sys
from threading import Thread
from urllib.parse import quote
from wsgiref.simple_server import make_server,WSGIRequestHandler

inp,out=map(lambda s:Path(s).resolve(),sys.argv[1:])
out.mkdir(parents=True,exist_ok=False)
f1=inp/"F11"
sys.path.insert(0,str(f1/"f1/p01"))
import test_p01 as signed

doc=json.loads((f1/"contracts/openapi.v2.json").read_bytes())
selected={"create_task","get_operations"}
routes={op["operationId"]:(method.upper(),doc["servers"][0]["url"]+path)
        for path,methods in doc["paths"].items() for method,op in methods.items() if op["operationId"] in selected}
assert set(routes)==selected
def references(value,root):
    if isinstance(value,dict):
        ref=value.get("$ref")
        if ref:
            file,_,address=ref.partition("#")
            target=json.loads((f1/"contracts"/file).read_bytes()) if file else root
            for name in address.lstrip("/").split("/"):
                if name:target=target[name.replace("~1","/").replace("~0","~")]
        for v in value.values():references(v,root)
    elif isinstance(value,list):
        for v in value:references(v,root)
references(doc,doc)
schema=json.loads((f1/"contracts/eaief.v2.schema.json").read_bytes());references(schema,schema)
class Quiet(WSGIRequestHandler):
    def log_message(self,*args):pass
replies=[]
for version in ("1.0","2.0.0-rc.2"):
    fixture=signed.ContractTests();fixture.setUp()
    try:
        with make_server("127.0.0.1",0,fixture.app.wsgi,handler_class=Quiet) as server:
            th=Thread(target=server.serve_forever);th.start()
            def call(op,actor,want,*,body=None,key="fixture",oid="",wire=version):
                verb,path=routes[op];path=path.replace("{id}",quote(oid,safe=""))
                payload=json.dumps(body).encode() if body is not None else None
                with closing(http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)) as client:
                    client.request(verb,path,payload,{"authorization":"Bearer "+actor,"EAIEF-Contract":wire,"Idempotency-Key":key,"content-type":"application/json"})
                    res=client.getresponse(); data=json.load(res)
                    signed.checked("Operation" if res.status in (200,202) else "Problem",data)
                    replies.append(dict(client=version,operation=op,actor=actor,wire=wire,key=key,request=body,route=path,status=res.status,expected=want,body=data))
                    assert res.status==want,(res.status,want)
                    return data
            try:
                body=signed.EX["Cmd_create_task"]
                if version=="1.0":
                    call("create_task","sim:requester",422,body=body)
                    call("get_operations","sim:requester",422,oid="never-issued")
                    continue
                create=call("create_task","sim:requester",202,body=body)
                oid=create["operation_id"]; replay=call("create_task","sim:requester",202,body=body)
                assert oid==replay["operation_id"]
                call("create_task","sim:requester",409,body={**body,"original_prompt":"different fixture"})
                current=call("get_operations","sim:requester",200,oid=oid)
                assert current==create
                call("get_operations","second:requester",404,oid=oid)
                fixture.app.grants.discard(("read_operation","sim","requester-user"))
                call("get_operations","sim:requester",403,oid=oid)
                with closing(sqlite3.connect(fixture.path)) as db:
                    ledger=db.execute("select tenant,principal,name,key,fingerprint,response from operation").fetchall()
                    assert len(ledger)==1 and json.loads(ledger[0][-1])==create
                    (out/"authority.json").write_text(json.dumps(ledger,indent=2),"utf8")
            finally:server.shutdown();th.join()
    finally:fixture.doCleanups()
(out/"requests.jsonl").write_text("".join(json.dumps(r)+"\n" for r in replies),"utf8")
(out/"sdk-routes.json").write_text(json.dumps(dict(openapi_sha=hashlib.sha256((f1/"contracts/openapi.v2.json").read_bytes()).hexdigest(),operations=routes,
    unknown_operation="unsupported",success_semantics="accepted/retrievable operation; no business effect verification",routes_origin="signed contract",references_resolved=True),indent=2),"utf8")
