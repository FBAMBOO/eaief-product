"""Independent predicate, raw input and aggregate checks against separately provisioned stores."""
from contextlib import closing
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from adapters.source.scoped import Unavailable


def run(card,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def test(case,actual,want):
        checks.append(dict(case=case,actual=actual,expected=want,passed=actual==want))
    with TemporaryDirectory() as f:
        root=Path(f).resolve()
        native=root/"source.sqlite"
        def sql(stmt,params=()):
            with closing(sqlite3.connect(native)) as db,db:return db.execute(stmt,params).fetchall()
        key="metric" if card=="S05" else "held-out-entity"
        event=dict(source_key=key,delegated_tenant="a",delegated_principal="p",source_revision=2)
        policy=dict(record_store=native.name,warehouse=native.name,profile="mature",metric_id=key)
        module=import_module("adapters.source.class_"+str(int(card[1:])))
        def read():
            try:return module.project(root,event,row,policy)
            except Unavailable:return None
        if card=="S04":
            row=dict(source_ref=key)
            sql("CREATE TABLE graph_binding(tenant,principal,object_id,revision,type_id,link,action,function_id)")
            for tenant,role,revision,link in (("b","p",2,"hidden"),("a","q",2,"outside"),("a","p",1,"old")):
                sql("INSERT INTO graph_binding VALUES(?,?,?,?,?,?,?,?)",(tenant,role,key,revision,"Entity",link,"read","sum"))
            test("wrong tenant role and revision excluded",read(),None)
            sql("INSERT INTO graph_binding VALUES(?,?,?,?,?,?,?,?)",("a","p",key,2,"Entity","owns","read","sum"))
            test("independent mapping",read()["link"],"owns")
            sql("UPDATE graph_binding SET function_id='   ' WHERE link='owns'")
            test("blank function is unresolved",read(),None)
            sql("UPDATE graph_binding SET function_id='sum' WHERE link='owns'")
            sql("INSERT INTO graph_binding SELECT * FROM graph_binding WHERE link='owns'")
            test("unresolved duplicate mappings",read(),None)
            policy["profile"]="none"
            test("explicit declared-source alternative",read(),dict(via="declared_source",entity=key))
        else:
            row=dict(metric_id=key,dialect="sqlite",aggregation="sum",measure="net",grain="tenant",filter="tenant",title="Net")
            sql("CREATE TABLE metric_title(tenant,principal,title,object_id)")
            sql("INSERT INTO metric_title VALUES('a','p','Net','metric')")
            sql("CREATE TABLE semantic_sales(tenant,principal,metric_revision,net)")
            for record in (("a","p",2,7),("a","p",2,-3),("b","p",2,999),("a","q",2,999),("a","p",1,999)):
                sql("INSERT INTO semantic_sales VALUES(?,?,?,?)",record)
            test("matched physical population",read()["value"],4)
            sql("INSERT INTO semantic_sales VALUES('a','p',2,'missing')")
            test("unknown observed input cannot become zero",read(),None)
            sql("DELETE FROM semantic_sales WHERE typeof(net)='text'")
            sql("DELETE FROM semantic_sales WHERE tenant='a' AND principal='p' AND metric_revision=2")
            test("no matching data",read(),None)
            sql("INSERT INTO semantic_sales VALUES('a','p',2,0)")
            test("measured zero",read()["value"],0)
            sql("INSERT INTO metric_title VALUES('a','p','Net','other')")
            test("same display name conflicting identity",read(),None)
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    print(sum(c["passed"] for c in checks),len(checks))


if __name__=="__main__":
    run(sys.argv[1],Path(sys.argv[2]))
