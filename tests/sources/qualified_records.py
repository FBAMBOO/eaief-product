"""Real native records for five independently specified RDBMS, catalog, RDL, ontology and semantic ports."""
from contextlib import closing
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"tests/sources")]
from scoped_fixture import scoped_fixture
from adapters.source.scoped import Unavailable
from seal import seal


def encode(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


SCHEMAS={
    "S01":"CREATE TABLE customer_measure(tenant,principal,customer,revision,net,watermark)",
    "S02":"",
    "S03":"CREATE TABLE report_source(tenant,principal,source_id,revision,definition)",
    "S04":"CREATE TABLE graph_binding(tenant,principal,object_id,revision,type_id,link,action,function_id)",
    "S05":"CREATE TABLE metric_title(tenant,principal,title,object_id); CREATE TABLE semantic_sales(tenant,principal,metric_revision,net)",
}


def prepare(kind):
    if kind=="S01":
        return "C908",dict(endpoint="warehouse-reader",warehouse="governed.sqlite"),("operation","endpoint","watermark","deadline","grain","schema")
    if kind=="S02":
        return "report:resource",dict(scopes=["assets:read"],min_revision=1),("lag","locator","owner","lineage")
    if kind=="S03":
        return "monthly-report",{},("definition","grant","expression","changed-file","invalid-rdl")
    if kind=="S04":
        return "payment-account",dict(profile="mature"),("ambiguous","instance","wrong-id")
    if kind=="S05":
        return "net_usd",dict(warehouse="governed.sqlite",metric_id="net_usd"),("title","dialect","grain","filter")
    raise ValueError(kind)


def build(kind,db,out,key,revision,case):
    role=("site_east","analyst")
    if kind=="S01":
        db.executemany("INSERT INTO customer_measure VALUES(?,?,?,?,?,?)",[
            (*role,key,revision,180,104),("site_west","analyst",key,revision,999,104),("site_east","other",key,revision,888,104)])
        row=dict(operation="select",endpoint="warehouse-reader",remaining_ms=500,grain="customer",customer=key,watermark=104)
        if case=="schema":db.execute("ALTER TABLE customer_measure ADD COLUMN drift")
        overrides={"operation":{"operation":"write"},"endpoint":{"endpoint":"sql-management"},"watermark":{"watermark":2},
                   "deadline":{"remaining_ms":0},"grain":{"grain":"business"}}
        return dict(row,**overrides.get(case,{})),dict(customer=key,net=180,watermark=104)
    if kind=="S02":
        row=dict(asset_id=key,published_revision=revision,owner="asset-owner",parents=["source:1","metric:2"],locator=f"catalog://{key}@{revision}")
        overrides={"lag":{"published_revision":revision-1},"locator":{"locator":"newest"},"owner":{"owner":""},"lineage":{"parents":[None]}}
        return dict(row,**overrides.get(case,{})),dict(asset_id=key,revision=revision,owner="asset-owner",lineage=row["parents"],locator=row["locator"])
    if kind=="S03":
        definition="SUM(net)"
        query="=Parameters!Dynamic" if case=="expression" else definition
        xml=('<Report xmlns="urn:qualified-local"><DataSources><DataSource Name="r"><DataSourceReference>warehouse/net</DataSourceReference>'
             '</DataSource></DataSources><DataSets><DataSet Name="Totals"><Query><DataSourceName>r</DataSourceName><CommandText>'
             +query+'</CommandText></Query></DataSet></DataSets><ReportParameters><ReportParameter Name="period"/></ReportParameters></Report>')
        file=out/f"report-r{revision}.rdl"
        file.write_text(xml if case!="invalid-rdl" else "<Report>",encoding="utf8")
        digest=sha256(file.read_bytes()).hexdigest()
        db.execute("INSERT INTO report_source VALUES(?,?,?,?,?)",(role[0],"other" if case=="grant" else role[1],
                    "warehouse/net",revision,"other-definition" if case=="definition" else definition))
        return dict(dataset="Totals",rdl_path=file.name,rdl_sha256="0"*64 if case=="changed-file" else digest),dict(
            dataset="Totals",source="warehouse/net",revision=revision,parameters=["period"],rdl_sha256=digest)
    if kind=="S04":
        principal="other" if case=="instance" else role[1]
        db.execute("INSERT INTO graph_binding VALUES(?,?,?,?,?,?,?,?)",(role[0],principal,key,revision,"Account","receives","read","total"))
        if case=="ambiguous":
            db.execute("INSERT INTO graph_binding VALUES(?,?,?,?,?,?,?,?)",(*role,key,revision,"Account","pays","read","total"))
        return dict(source_ref="other" if case=="wrong-id" else key),dict(via="mapped",entity=key,type="Account",link="receives",action="read",function="total")
    title=f"Local net {revision}"
    db.execute("INSERT INTO metric_title VALUES(?,?,?,?)",(*role,title,key))
    db.executemany("INSERT INTO semantic_sales VALUES(?,?,?,?)",[(*role,revision,80),(*role,revision,-7),("site_west","analyst",revision,88),
                                                                  ("site_east","other",revision,99)])
    if case=="title":db.execute("INSERT INTO metric_title VALUES(?,?,?,?)",(*role,title,"units"))
    row=dict(metric_id=key,dialect="other" if case=="dialect" else "sqlite",aggregation="sum",measure="net",
             grain="day" if case=="grain" else "tenant",filter="all" if case=="filter" else "tenant",title=title)
    return row,dict(metric=key,grain="tenant",value=73,version=revision)


def run(kind,inputs,pg,out,seal_result=True):
    open_source=import_module(f"adapters.source.class_{int(kind[1:])}").open_source
    out.mkdir(parents=True,exist_ok=False)
    native=out/"governed.sqlite"
    with closing(sqlite3.connect(native)) as db,db:
        db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
        db.executescript(SCHEMAS[kind])
    key,extra,invalid=prepare(kind)
    policy=dict(record_store=native.name,**extra)
    checks=[]
    def check(case,want,got):
        checks.append(dict(case=case,expected=want,actual=got,passed=want==got))
        if not checks[-1]["passed"]:raise AssertionError(checks[-1])
    def denied(case,call):
        try:call()
        except Unavailable:check(case,True,True);return
        check(case,True,False)
    with scoped_fixture(inputs,pg,out,kind,policy=policy) as (cat,ledger,set_grant,_,observer):
        port=open_source(cat,out)
        def seed(revision,case="positive",native_principal="analyst"):
            with closing(sqlite3.connect(native)) as db,db:
                row,wanted=build(kind,db,out,key,revision,case)
                raw=encode(row)
                db.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",("site_east",key,revision,native_principal,raw))
            ledger.event("site_east",key,revision,{"native_sha256":sha256(raw).hexdigest(),"source_key":"untrusted-id",
                         "source_revision":0,"source_policy":{"record_store":"wrong"}},acl=["analyst"])
            return wanted
        expected=seed(1)
        ledger.event("site_west","other-tenant",1,{},acl=["analyst"])
        ledger.event("site_east","denied",1,{},acl=["another"])
        check("native-specific fetch",expected,port.call("fetch",key))
        check("source contract read alias",expected,port.call("read",key))
        check("positive filter before discovery",[key],port.call("discover"))
        check("same native snapshot",{key:expected},port.call("snapshot"))
        check("allowed search term",{key:expected},port.call("search",needle=""))
        check("unmatched search",{},port.call("search",needle="missing-witness-02"))
        check("current resource permission",True,port.call("verify_acl",key))
        check("filtered change metadata",[(key,1)],[(x["key"],x["revision"]) for x in port.call("changes")])
        for op in ("describe","probe","capabilities","health"):
            check("positive "+op,[kind,"site_east",1],[port.call(op)[v] for v in ("source","tenant","epoch")])
        denied("unknown action refused",lambda:port.call("other"))
        denied("source-owned revoke",lambda:port.call("revoke"))
        denied("cross tenant",lambda:port.call("fetch","other-tenant"))
        denied("missing object permission",lambda:port.call("fetch","denied"))
        if kind=="S04":
            set_grant(2,True,policy=dict(policy,profile="none"))
            check("no graph alternatives",{"via":"declared_source","entity":key},port.call("read",key))
            set_grant(3,True,policy=dict(policy,profile="partial"))
            check("partial ontology uses actual authorized map",expected,port.call("read",key))
        for rev,case in enumerate(invalid,2):
            seed(rev,case)
            denied("domain negative/"+case,lambda:port.call("fetch",key))
            if kind=="S01" and case=="schema":
                with closing(sqlite3.connect(native)) as db,db:db.execute("ALTER TABLE customer_measure DROP COLUMN drift")
        new=2+len(invalid)
        seed(new,native_principal="another")
        denied("source directory permission cannot substitute native role",lambda:port.call("read",key))
        expected=seed(new+1)
        check("first valid source correction",expected,port.call("read",key))
        ledger.event("site_east",key,new+2,{},"delete",acl=["analyst"])
        ts=port.call("tombstones")
        check("physical deletion visible once",[(key,new+2)],[(r["key"],r["revision"]) for r in ts])
        denied("deleted source unavailable",lambda:port.call("fetch",key))
        check("old cursor does not replay deleted row",[],port.call("changes",after=ts[0]["seq"]))
        set_grant(7,False)
        for op in ("describe","capabilities","probe","health","discover","fetch","search","snapshot","changes","tombstones","verify_acl"):
            denied("actual grant withdrawn/"+op,lambda op=op:port.call(op,key))
        set_grant(8,True)
        current=seed(new+3)
        port=open_source(cat,out)
        for op in ("describe","capabilities","probe","health"):
            check("recovered "+op,8,port.call(op)["epoch"])
        check("reopen fetch/ACL/snapshot/discovery/search",[current,True,{key:current},[key],{key:current}],
              [port.call("fetch",key),port.call("verify_acl",key),port.call("snapshot"),port.call("discover"),port.call("search")])
        check("recovered changes/tombstone",[new+3,new+2],[port.call("changes",after=ts[0]["seq"])[0]["revision"],port.call("tombstones")[0]["revision"]])
        ledger.event("site_east",key,None,{},acl=["analyst"])
        denied("missing source version blocks hard evidence",lambda:port.call("fetch",key))
        check("closed","closed",port.call("close"))
        denied("cannot reopen a closed handle",lambda:port.call("read",key))
        source=observer.execute("SELECT tenant,source_key,entity_id,revision,authorized FROM eaief_catalog.source_evidence ORDER BY 1,2,3,4").fetchall()
        with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as d:
            changes=d.execute("SELECT seq,tenant,key,revision,op,acl FROM events ORDER BY seq").fetchall()
        with closing(sqlite3.connect(native.as_uri()+"?mode=ro",uri=True)) as d:
            raw_rows=[[*r[:4],sha256(r[4]).hexdigest()] for r in d.execute("SELECT * FROM native_record ORDER BY revision")]
        (out/"observations.json").write_text(json.dumps(dict(postgres=source,journal=changes,original_records=raw_rows),indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(x)+"\n" for x in checks),encoding="utf8")
    print(kind,len(checks))
    if seal_result:
        seal(root,"W04-"+kind,out,[f"adapters/source/class_{int(kind[1:])}/__init__.py","adapters/source/native_records.py",
             "adapters/source/scoped.py","adapters/source/_source_port.py","tests/sources/qualified_records.py",
             "tests/sources/scoped_fixture.py","tests/catalog/source_fixture.py"],
             "Verified scoped local native source, real M02/M03 identity, scoped raw bytes plus primary role/version reads, "
             "source-specific counterexamples, withdrawal/recovery. No external instance, business or F4 qualification.",
             "service/python -I -B tests/sources/qualified_records.py "+kind+" <inputs> <pg bin> <new out>")


if __name__=="__main__":
    run(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
