"""Two source roles, live profile authority and local receiver for frozen synthetic context cases."""
from contextlib import contextmanager,closing
from dataclasses import asdict
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from threading import Thread
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/catalog")]
from eaief.catalog import Catalog
from eaief.gates.profiles import ProfileGate,encoded
from source_fixture import claim,provision,publish


@contextmanager
def authority(inputs,pg,out,cases,*,on_receive=None):
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    sys.path.insert(0,str(inputs/"F11/f1/p04"))
    import gate as frozen
    import run as frozen_fixture
    gate_origin=out/"gate-authority.sqlite"
    gate_token=secrets.token_urlsafe(24)
    secret=secrets.token_urlsafe(24)
    received=[]
    handler=[on_receive]
    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path!="/completion" or self.headers.get("Authorization")!="Bearer "+secret:
                self.send_error(403);return
            raw=self.rfile.read(int(self.headers["Content-Length"]))
            doc=json.loads(raw)
            result=handler[0](self.headers["X-Context-Task"],self.headers["X-Context-Strategy"],raw) if handler[0] else {"accepted":True}
            received.append(dict(task=self.headers["X-Context-Task"],strategy=self.headers["X-Context-Strategy"],
                                 sha256=sha256(raw).hexdigest(),body=doc))
            body=json.dumps(result).encode()
            self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    with closing(sqlite3.connect(gate_origin,isolation_level=None)) as gate_db,ThreadingHTTPServer(("127.0.0.1",0),Sink) as receiver:
        gate_db.executescript((ROOT/"src/eaief/gates/profiles/authority.sql").read_text())
        g=ProfileGate(inputs,gate_origin,out/"gate-observations.sqlite",token=gate_token,clock=lambda:100)
        token_pin=sha256(gate_token.encode()).hexdigest()
        worker=Thread(target=receiver.serve_forever)
        worker.start()
        try:
            with provision(ROOT,inputs,pg,out,mappings={"item":"context_item","policy":"context_grant","d":"descriptor","principal":"principal"}) as (clients,db,observer,_):
                register,store,refs=clients["site_east"]
                catalog=Catalog(store,register,refs["file"])
                def publish_item(task,entity,val,revision=1,authorized=True):
                    row=claim(val,revision,revision,field="item",end=2**52)
                    del row["known_until"]
                    publish(db,"site_east","file",entity,row,authorized=authorized)
                    catalog.capture(entity,revision)
                grants={}
                def publish_grant(task,rev,overrides=None):
                    grant=dict(grants[task],**(overrides or {}))
                    row=claim(grant,rev,rev,field="policy",end=2**52)
                    del row["known_until"]
                    publish(db,"site_east","file","@context/analyst/"+task,row)
                    catalog.capture("@context/analyst/"+task,rev)
                for c in cases:
                    task=c["case"]
                    orig=c["req"]
                    names=[]
                    for i,raw in enumerate(c["snap"]["items"]):
                        entity=task+"/item-"+str(i)
                        names.append(entity)
                        tenant="site_east" if raw["tenant"]==orig["tenant"] else "site_west"
                        publish_item(task,entity,dict(raw,tenant=tenant),authorized=raw["approved"] is True and tenant=="site_east")
                    binding=frozen.Binding(tenant="site_east",subject="analyst",task=task,stage="G2",scope=orig["scope"],
                                           epoch=str(orig["epoch"]),snapshot="source-snapshot/"+task,purpose="analysis")
                    setup=frozen_fixture.fixture(["CAP-02"],"G2",dict.fromkeys(frozen.DIMENSIONS,3),binding)
                    spec={k:v for k,v in setup.items() if k not in ("registry","binding")}|{"binding":asdict(binding)}
                    gate_db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?)",("site_east","analyst",task,"G2",encoded(spec)))
                    gate_db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(token_pin,"site_east","analyst",task,"G2"))
                    grants[task]=dict(actor="analyst",task=task,scope=orig["scope"],epoch=orig["epoch"],stage="G2",purpose="analysis",
                                      destination="SIM-local-model",port=receiver.server_port,credential_ref="receiver/context",allow=True,
                                      required=orig["required"],as_of=orig["as_of"],known_at=orig["as_of"],entities=names,expires=int(time())+7200,
                                      token_budget=1024,output_cap=2,gate_snapshot="source-snapshot/"+task,question=c["question"],
                                      model_options=dict(seed=42,temperature=.2,grammar="root ::= [ABC]",stop=["\n"]),
                                      prompt_suffix=" ".join(k+") "+str(v)+" "+c["unit"] for k,v in zip("ABC",c["options"]))+" Respond with one letter.")
                    publish_grant(task,1)
                yield dict(catalog=catalog,gate=g,receiver=received,resolve_credential=lambda ref:secret if ref=="receiver/context" else None,
                           grant=publish_grant,item=publish_item,grants=grants,db=db,observer=observer,gate_db=gate_db,handler=handler)
        finally:
            receiver.shutdown()
            worker.join()
