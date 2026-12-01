"""Use a real low-privilege PG source steward to publish temporal corrections and bind mapping consent to exact evidence."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory, gettempdir

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/catalog"),str(ROOT/"tests/knowledge")]
from eaief.catalog import Catalog
from eaief.relations import Relations
from source_fixture import provision,claim,publish
from authority_fixture import NativeKnowledge

def main(out):
    inputs=ROOT/".runtime/verified";pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False);checks=[];native={}
    def check(case,test,actual,expected):
        checks.append(dict(case=case,test=test,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    def no(case,label,operation):
        try:operation()
        except (ValueError,PermissionError):refused=True
        else:refused=False
        check(case,label,refused,True)
    t="site_east"
    with TemporaryDirectory(prefix="eaief-source-steward-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp)
        with provision(ROOT,inputs,pg,home,mappings={"v":"descriptor","rel":"relation","map":"mapping"}) as (clients,admin,observer,_):
            reg,store,refs=clients[t]
            cat={k:Catalog(store,reg,v) for k,v in refs.items()}
            def fact(db,source,entity,field,version,known,value):
                row=claim(value,version,known,end=40,field=field)
                del row["known_until"]
                return publish(db,t,source,entity,row)
            owner="eaief_sim_source_steward"
            secret=secrets.token_urlsafe(24)
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(sql.Identifier(owner),sql.Literal(secret)))
            admin.execute("GRANT USAGE ON SCHEMA eaief_catalog TO eaief_sim_source_steward")
            admin.execute("GRANT INSERT ON eaief_catalog.source_evidence TO eaief_sim_source_steward")
            admin.execute("""CREATE POLICY scoped_fixture ON eaief_catalog.source_evidence FOR INSERT TO eaief_sim_source_steward
                            WITH CHECK (tenant='site_east' AND source_key='file' AND entity_id='rate' AND revision=3)""")
            # Two independent, initially approved records overlap at the same effective and recorded instant.
            v1=fact(admin,"file","rate","v",1,2,7)
            cat["file"].capture("rate",1)
            prior=cat["file"].resolve("rate","descriptor",8,10)
            v2=fact(admin,"file","rate","v",2,2,8)
            cat["file"].capture("rate",2)
            def read_rate(at=10):return cat["file"].resolve("rate","descriptor",8,at)
            conflict=read_rate()
            check("T-AC04-P","same endpoint overlapping authority is diagnosed with both version roots",
                  [conflict["status"],sorted(w["sha256"] for w in conflict["candidates"])],["conflict",sorted([v1,v2])])
            with psycopg.connect(host="127.0.0.1",port=admin.info.port,dbname="postgres",user=owner,password=secret,autocommit=True) as steward:
                with steward.transaction():
                    who=steward.execute("SELECT current_user,txid_current()").fetchone()
                    v3=fact(steward,"file","rate","v",3,9,9)
                    precommit=observer.execute("SELECT count(*) FROM eaief_catalog.source_evidence WHERE entity_id='rate' AND revision=3").fetchone()[0]
                    check("T-AC04-P","uncommitted correction invisible to independent origin reader",precommit,0)
                witnessed=observer.execute("""SELECT xmin::text,source_digest,body->>'known' FROM eaief_catalog.source_evidence
                                              WHERE tenant=%s AND entity_id='rate' AND revision=3""",(t,)).fetchone()
                check("T-AC04-P","single transaction committed by authorized source role",list(witnessed),[str(who[1]),v3,"9"])
                check("T-AC04-P","source role lacks superuser",steward.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0],False)
            cat["file"].capture("rate",3)
            cur=read_rate()
            check("T-AC04-P","corrected current fact and concrete revision",[cur["status"],cur["value"],cur["evidence"]["sha256"]],["fact",9,v3])
            check("T-AC04-R","historical conflict remains accessible via original recorded instant",read_rate(7)["status"],"conflict")
            check("T-AC04-R","old snapshot remains reproducible, new authority has a distinct hash",
                  [cat["file"].resolve("rate","descriptor",8,10,snapshot=prior["snapshot"])["value"],prior["snapshot"]!=cur["snapshot"]],[7,True])
            native["temporal"]=dict(source_actor=who[0],transaction=who[1],before=prior,overlap=conflict,after=cur,source_observation=witnessed)
            terms=dict(name="Net",unit="USD",grain="account-month",domain="Finance",value=2)
            left=fact(admin,"file","q-left","rel",1,1,dict(terms,identity=dict(namespace="ontology",id="A")))
            right=fact(admin,"sql","q-right","rel",1,1,dict(terms,identity=dict(namespace="source-local",id="R")))
            key='@mapping/'+json.dumps(["sql","q-right"],separators=(",",":"))
            approval=fact(admin,"api",key,"map",1,1,dict(source_sha256=right,canonical="A"));cat["api"].capture(key,1)
            relation=Relations({k:cat[k] for k in ("file","sql")},home/"relations.sqlite","mature",cat["api"])
            try:
                relation.observe("file","q-left",1);relation.observe("sql","q-right",1)
                def resolve():return relation.evaluate("roll-forward","Net","USD","account-month","Finance",8,10)
                old=resolve()
                check("T-AC03-R","old exact native approval resolves original candidate",[old["status"],old["published"]],["candidate",False])
                changed=fact(admin,"sql","q-right","rel",2,5,dict(terms,identity=dict(namespace="source-local",id="R-new")))
                relation.observe("sql","q-right",2)
                amb=resolve()
                check("T-AC03-R","old approval does not establish replacement equivalence",
                      [amb["status"],amb["value"],amb["published"],sorted(amb["roots"])],["conflict",None,False,sorted([left,changed])])
                native["mapping"]=dict(original=old,old_approval_sha256=approval,after=amb)
            finally:relation.close()
            # Feed the exact provenance into normal M13. Attempt the former approved evidence
            # when reviewing the new bytes and check the independent knowledge history.
            auth=NativeKnowledge(home,tenants=[t]);key="map-roll-forward"
            def service(role):return auth.service(inputs,role,t)
            app1=None
            for rev,report in ((1,old),(2,amb)):
                spec,body,val,app=auth.content(t,key,rev,text=json.dumps(report,sort_keys=True))
                service("author").feedback(spec,body)
                service("verifier").transition(key,rev,2,"verified",proof_ref=val)
                if rev==1:
                    app1=app
                    service("business_approver").transition(key,rev,3,"accepted",proof_ref=app)
                    service("publisher").transition(key,rev,4,"active")
                else:
                    no("T-AC03-R","earlier signed published approval denied for changed mapping",
                       lambda:service("business_approver").transition(key,rev,3,"accepted",proof_ref=app1))
                    no("T-AC03-R","new equivalence cannot be published before its own approval",
                       lambda:service("publisher").transition(key,rev,3,"active"))
            with closing(sqlite3.connect(auth.state.resolve().as_uri()+"?mode=ro",uri=True)) as reader:
                heads=reader.execute("SELECT revision,state FROM history WHERE tenant=? AND knowledge_id=? AND state='active'",(t,key)).fetchall()
            check("T-AC03-R","ordinary independent source reader sees only original published mapping",list(map(list,heads)),[[1,"active"]])
    for name,data in (("checks",checks),("native",native)):
        with (out/(name+".json")).open("x",encoding="utf8") as f:json.dump(data,f,indent=2,ensure_ascii=False)
    print(len(checks),"native temporal/mapping assertions")
if __name__=="__main__":main(Path(sys.argv[1]).resolve())
