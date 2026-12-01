"""Exercise typed watermarks, delegated catalog scopes and unique RDL query binding."""
from contextlib import closing
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from qualified_records import prepare,build,encode,run,SCHEMAS,root,Unavailable,scoped_fixture,seal


def main(kind,inputs,pg,out):
    run(kind,inputs,pg,out,seal_result=False)
    extra=out/"extra"
    extra.mkdir()
    key,policy,_=prepare(kind)
    policy=dict(policy,record_store="governed.sqlite")
    dbpath=extra/policy["record_store"]
    tests=[]
    with closing(sqlite3.connect(dbpath)) as db,db:
        db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
        db.executescript(SCHEMAS[kind])
    cases={"S01":("bool","float","text","valid"),"S02":("string","mapping","wrong-string","valid"),
           "S03":("duplicate-query","duplicate-command","duplicate-selector","duplicate-reference","valid")}[kind]
    with scoped_fixture(inputs,pg,extra,kind,policy=policy) as (cat,ledger,set_grant,*_):
        port=import_module(f"adapters.source.class_{int(kind[1:])}").open_source(cat,extra)
        for n,case in enumerate(cases,2):
            with closing(sqlite3.connect(dbpath)) as db,db:
                row,_=build(kind,db,extra,key,n,"positive")
                if kind=="S01":
                    db.execute("UPDATE customer_measure SET watermark=1 WHERE revision=?",(n,))
                    row["watermark"]={"bool":True,"float":1.0,"text":"1","valid":1}[case]
                if kind=="S02":
                    new_scope={"string":"assets:read","mapping":{"assets:read":True},"wrong-string":"assets:read-more","valid":["assets:read"]}[case]
                    set_grant(n,True,policy=dict(policy,scopes=new_scope))
                if kind=="S03" and case!="valid":
                    path=extra/row["rdl_path"]
                    source=path.read_text("utf8")
                    old,new={"duplicate-query":("</Query>","</Query><Query><CommandText>other</CommandText></Query>"),
                             "duplicate-command":("</CommandText>","</CommandText><CommandText>other</CommandText>"),
                             "duplicate-selector":("</DataSourceName>","</DataSourceName><DataSourceName>other</DataSourceName>"),
                             "duplicate-reference":("</DataSourceReference>","</DataSourceReference><DataSourceReference>other</DataSourceReference>")}[case]
                    path.write_text(source.replace(old,new),encoding="utf8")
                    row["rdl_sha256"]=sha256(path.read_bytes()).hexdigest()
                raw=encode(row)
                db.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",("site_east",key,n,"analyst",raw))
            ledger.event("site_east",key,n,{"native_sha256":sha256(raw).hexdigest()},acl=["analyst"])
            try:port.call("read",key);visible=True
            except Unavailable:visible=False
            wanted=case=="valid"
            tests.append(dict(case=case,expected=wanted,actual=visible,passed=visible==wanted))
    with (out/"checks.jsonl").open("a",encoding="utf8") as f:
        for result in tests:f.write(json.dumps(result)+"\n")
    source=json.loads((root/"evidence"/("W04-"+kind)/"attempt-001/manifest.json").read_bytes())
    seal(root,"W04-"+kind,out,[*source["components"],"tests/sources/qualified_contract_fixes.py"],source["scope"],
         "service/python -I -B tests/sources/qualified_contract_fixes.py "+kind+" <inputs> <pg bin> <new out>")


if __name__=="__main__":
    main(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
