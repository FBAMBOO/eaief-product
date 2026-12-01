"""Bind the three qualified W04 native media to distinct source steward and native tenant roles."""
from pathlib import Path
import os
import secrets
import sys
import psycopg
from psycopg import sql
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/catalog"),str(ROOT/"tests/sources")]
from eaief.catalog import Catalog
from eaief.ui.view_2 import SourceRegistry
from adapters.source import SourceSync
from source_fixture import provision,claim,publish
from feed_fixture import feeds
from ingestion import descriptor


def register_sources(stack,inputs,pg,directory):
    directory.mkdir(parents=True,exist_ok=False)
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    clients,admin,observer,_=stack.enter_context(provision(ROOT,inputs,pg,directory,mappings={"permit":"feed"}))
    native,write,requests=stack.enter_context(feeds(directory))
    reg,store,refs=clients["site_east"]
    def event(n,item,op,v,t="site_east"):return dict(cursor=n,tenant=t,id=item,version=n,kind=op,value=v)
    write([event(1,"old","upsert","sample"),event(2,"visible","upsert","current"),event(3,"old","delete",None),event(4,"foreign","upsert","private","site_west")])
    admin.execute((ROOT/"src/eaief/ui/view_2/authority.sql").read_text("utf8"))
    login,actor,pw="east_source_registrar","source-steward",secrets.token_urlsafe(24)
    admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE eaief_source_registrar").format(sql.Identifier(login),sql.Literal(pw)))
    bykey={}
    for key,driver,loc in (("file","json-file",dict(location=native["json"].name)),("sql","sqlite-readonly",dict(location=native["sql"].name)),
                            ("api","loopback-http",dict(port=native["port"],max_response_bytes=100000))):
        cat=Catalog(store,reg,refs[key]);desc=descriptor(key,"analyst",1,True)
        grant=dict(protocol=driver,actor="analyst",descriptor=desc,epoch=1,deletions_observable=True,**loc)
        fact=claim(grant,1,1,end=2**53-1,field="permit");del fact["known_until"]
        publish(admin,"site_east",key,"@feed/analyst",fact);cat.capture("@feed/analyst",1)
        admin.execute("INSERT INTO eaief_source_workspace.bindings(login,tenant,actor,source_key,auth_ref) VALUES(%s,'site_east',%s,%s,%s)",(login,actor,key,desc["auth_ref"]))
        admin.execute("UPDATE eaief_store.tenant_source SET active=false WHERE tenant='site_east' AND source_key=%s",(key,))
        projection=directory/(key+"-projection.sqlite")
        def port(key=key,cat=cat,path=projection):
            return SourceSync(cat,path,directory,lambda ref:native["token"] if ref=="credential-index/"+key else None)
        port().close()
        bykey[key]=port
    def connect():return psycopg.connect(host="127.0.0.1",port=admin.info.port,dbname=admin.info.dbname,user=login,password=pw)
    def resolve(p):
        if (p["tenant"],p["actor"])!=("site_east",actor):raise PermissionError()
        return connect,lambda key:bykey[key]()
    return SourceRegistry(resolve),{actor:"source_admin"},dict(observer=observer,ports=bykey,native=native,directory=directory)
