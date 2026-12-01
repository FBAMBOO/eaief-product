"""Exercise normal scoped restore against an older backup and a newer live projection."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/knowledge")]
from authority_fixture import NativeKnowledge,SCOPE
from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    inputs=ROOT/".runtime/verified"
    authority=NativeKnowledge(out)
    source=out/"consumer.sqlite"
    backup=out/"old.sqlite"
    initialize_projection("local",source)
    def reader(tenant):
        return KnowledgeConsumers(authority.service(inputs,"reader",tenant),{"local":source})
    def publish(tenant,key,epoch=1):
        meta,body,val,approval=authority.content(tenant,key,1,epoch=epoch)
        authority.service(inputs,"author",tenant).feedback(meta,body)
        for step,(role,state,proof) in enumerate((("verifier","verified",val),("business_approver","accepted",approval),
                                                   ("publisher","active",None)),2):
            authority.service(inputs,role,tenant).transition(key,1,step,state,proof_ref=proof)
        reader(tenant).cache("local",key,1,SCOPE)
        return body
    def state():
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
            return {(t,k):[json.loads(scope),sha256(body).hexdigest()] for t,k,scope,body in
                    db.execute("SELECT tenant,knowledge_id,scope,body FROM projection ORDER BY 1,2")}
    def add_backup(path):
        with closing(sqlite3.connect(source)) as db,closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
    for key in ("restored","misbound","collides","retired"):
        publish("tenant-A",key)
    foreign=publish("tenant-B","retired")
    add_backup(backup)
    latest=publish("tenant-A","after-backup")
    scope=rfc8785.dumps(SCOPE)
    other=rfc8785.dumps(["different","SIM","custody"])
    with closing(sqlite3.connect(source)) as db,db:
        db.execute("DELETE FROM projection WHERE tenant=? AND knowledge_id=?",("tenant-A","restored"))
        db.execute("UPDATE projection SET scope=?,body=? WHERE tenant=? AND knowledge_id=?",
                   (other,b"outside selected restore scope","tenant-A","collides"))
        db.execute("INSERT INTO projection VALUES(?,?,1,?,?)",("tenant-A","obsolete",scope,b"no current source"))
    with closing(sqlite3.connect(backup)) as db,db:
        db.execute("UPDATE projection SET body=? WHERE tenant=? AND knowledge_id=?",(b"wrong bytes","tenant-A","misbound"))
    east=reader("tenant-A")
    checks=[]
    def expect(name,actual,want):
        checks.append(dict(case=name,actual=actual,expected=want))
        assert actual==want,checks[-1]
    expect("restore returns the count of eligible in-scope backup entries",east.restore("local",backup),2)
    first=state()
    expect("still eligible post-backup row",east.read("local","after-backup",1,SCOPE)==latest,True)
    expect("separate tenant unaffected",reader("tenant-B").read("local","retired",1,SCOPE)==foreign,True)
    expect("invalid backup body cannot replace valid live projection",
           east.read("local","misbound",1,SCOPE)==b"source-verified tenant-A/misbound/1",True)
    expect("eligible backup restores missing live row",east.read("local","restored",1,SCOPE)==b"source-verified tenant-A/restored/1",True)
    expect("unrelated scope with colliding key retained",first["tenant-A","collides"][0],json.loads(other))
    expect("obsolete scoped live row pruned",("tenant-A","obsolete") in first,False)
    expect("same backup replay keeps eligible row-count contract",east.restore("local",backup),2)
    expect("idempotent content",state()==first,True)
    authority.service(inputs,"security","tenant-A").transition("retired",1,5,"revoked",reason="end synthetic claim")
    new=publish("tenant-A","after-withdrawal",2)
    east.restore("local",backup)
    expect("withdrawn version absent physically",("tenant-A","retired") in state(),False)
    expect("new eligible row after withdrawal survives backup recovery",east.read("local","after-withdrawal",1,SCOPE)==new,True)
    expect("other tenant still usable",reader("tenant-B").read("local","retired",1,SCOPE)==foreign,True)
    module=ROOT/"src/eaief/knowledge/invalidation/__init__.py"
    (out/"checks.json").write_text(json.dumps(dict(tested_product_sha256=sha256(module.read_bytes()).hexdigest(),
        cases=checks),indent=2),encoding="utf-8")
    print(len(checks),"normal restore checks passed")


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
