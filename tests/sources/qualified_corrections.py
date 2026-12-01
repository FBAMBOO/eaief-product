"""Replay the shared normal contract and the source-native graph/numeric corrections."""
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
    extra=out/"native-controls"
    extra.mkdir()
    key,policy,_=prepare(kind)
    policy=dict(policy,record_store="governed.sqlite")
    tests=[]
    path=extra/"governed.sqlite"
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
        db.executescript(SCHEMAS[kind])
        row,expected=build(kind,db,extra,key,1,"positive")
        raw=encode(row)
        db.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",("site_east",key,1,"analyst",raw))
    with scoped_fixture(inputs,pg,extra,kind,policy=policy) as (catalog,ledger,*_):
        port=import_module(f"adapters.source.class_{int(kind[1:])}").open_source(catalog,extra)
        ledger.event("site_east",key,1,{"native_sha256":sha256(raw).hexdigest()},acl=["analyst"])
        if kind=="S04":
            changes=[(column,blank) for column in ("type_id","link","action","function_id") for blank in ("  ","\t")]
        else:
            changes=[("net",v) for v in ("missing",None,"2.5",b"bytes",float("inf"))]
        for column,value in changes:
            with closing(sqlite3.connect(path)) as db,db:
                if kind=="S04":
                    before=db.execute("SELECT "+column+" FROM graph_binding").fetchone()[0]
                    db.execute("UPDATE graph_binding SET "+column+"=?",(value,))
                else:
                    db.execute("INSERT INTO semantic_sales VALUES('site_east','analyst',1,?)",(value,))
            try:port.call("fetch",key);refused=False
            except Unavailable:refused=True
            tests.append(dict(case=column+" "+repr(value),expected=True,actual=refused,passed=refused))
            with closing(sqlite3.connect(path)) as db,db:
                if kind=="S04":db.execute("UPDATE graph_binding SET "+column+"=?",(before,))
                else:db.execute("DELETE FROM semantic_sales WHERE rowid=(SELECT MAX(rowid) FROM semantic_sales)")
            is_present=port.call("fetch",key)==expected
            tests.append(dict(case="valid native state restored "+repr(value),expected=True,actual=is_present,passed=is_present))
    with (out/"checks.jsonl").open("a",encoding="utf8") as file:
        for case in tests:file.write(json.dumps(case)+"\n")
    source=json.loads((root/"evidence"/("W04-"+kind)/"attempt-001/manifest.json").read_bytes())
    seal(root,"W04-"+kind,out,[*source["components"],"tests/sources/qualified_corrections.py"],source["scope"],
         "service/python -I -B tests/sources/qualified_corrections.py "+kind+" <inputs> <pg bin> <new out>")


if __name__=="__main__":
    main(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
