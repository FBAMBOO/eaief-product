"""Exercise three separately addressed source media and reopen their product checkpoints."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"src"),str(root/"tests/catalog"),str(Path(__file__).resolve().parent)]
from adapters.source import SourceSync
from eaief.catalog import Catalog
from source_fixture import claim,provision,publish as publish_authority
from feed_fixture import feeds


def descriptor(source,actor,epoch,observable):
    scope=dict(domains=["fixtures"],environment="SIM",purpose="source-ingestion",resource_ids=[source],
               data_classes=["internal"],constraints=["read-only"])
    return dict(id=source,tenant="site_east",revision=1,type="synthetic-native-"+source,owner="source-steward",
                authority_scope=dict(claim_kind="native-observation",domain="fixtures",owner_ref="source-steward",
                                     scope=scope,rule_version="1"),
                auth_ref="credential-index/"+source,contract_version="2.0",methods=["describe","snapshot","change_feed","health"],
                locator_format="fixture://"+source+"/{id}",freshness_policy=dict(policy_ref="local",max_lag_seconds=60),
                sync_cursor=None,delete_semantics="observable" if observable else "unknown",
                retention=dict(policy_ref="fixture-life",ttl_seconds=86400,delete_propagation="event" if observable else "unknown",
                               residency="local",allow_replication=False),residency="local",health="unknown",
                snapshot_consistency="watermark_only",source_epoch="s1",acl_epoch=str(epoch),connector_version="1",
                supports_changes=True,supports_acl_events=False,producer_ref=actor,state="active")


def run(inputs,pg,out):
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,exp,got):
        item=dict(case=name,expected=exp,actual=got,passed=exp==got)
        checks.append(item)
        if exp!=got:raise AssertionError(item)
    def blocked(name,act):
        try:act()
        except (ValueError,PermissionError):check(name,True,True);return
        check(name,True,False)
    def event(cursor,k,version,op,value,tenant="site_east"):
        return dict(cursor=cursor,tenant=tenant,id=k,version=version,kind=op,value=value)
    base=[event(1,"shared",1,"upsert","old"),event(2,"shared",1,"upsert","foreign-private","site_west")]
    next_rows=base+[event(3,"shared",2,"upsert","new"),event(4,"next",1,"upsert","visible")]
    actual={}
    with provision(root,inputs,pg,out,mappings={"permit":"feed"}) as (clients,authority,observer,_),feeds(out) as (native,publish,requests):
        reg,store,refs=clients["site_east"]
        for source,driver,origin in [("file","json-file",dict(location=native["json"].name)),
                                     ("sql","sqlite-readonly",dict(location=native["sql"].name)),
                                     ("api","loopback-http",dict(port=native["port"],max_response_bytes=100000))]:
            cat=Catalog(store,reg,refs[source])
            def bind(epoch,observable):
                d=descriptor(source,"analyst",epoch,observable)
                config=dict(protocol=driver,actor="analyst",descriptor=d,epoch=epoch,deletions_observable=observable,**origin)
                fact=claim(config,epoch,epoch,field="permit",end=2**53-1)
                del fact["known_until"]
                publish_authority(authority,"site_east",source,"@feed/analyst",fact)
                cat.capture("@feed/analyst",epoch)
            bind(1,True)
            projection=out/(source+"-projection.sqlite")
            def open_port():
                return SourceSync(cat,projection,out,lambda ref:native["token"] if ref=="credential-index/"+source else None)
            port=open_port()
            publish(base)
            a=port.sync()
            reg._check("SourceDescriptor",a["descriptor"])
            check(source+"/frozen SourceDescriptor",sorted(descriptor(source,"analyst",1,True)),sorted(a["descriptor"]))
            check(source+"/initial snapshot vector",{source:1},a["snapshot_vector"])
            check(source+"/tenant-filtered snapshot",{"shared":"old"},port.snapshot())
            check(source+"/no private historic payload in event receipt",False,any("value" in row for row in a["events"]))
            publish(next_rows)
            check(source+"/incremental",{source:4},port.sync()["snapshot_vector"])
            before=port.snapshot()
            check(source+"/two changes",{"shared":"new","next":"visible"},before)
            port.close()
            port=open_port()
            check(source+"/reopen",before,port.snapshot())
            check(source+"/checkpoint after reopen",[],port.sync()["events"])
            changed=[dict(row,value="modified") if row["cursor"]==1 else row for row in next_rows]
            publish(changed)
            blocked(source+"/changed full history",lambda:port.sync(full=True))
            blocked(source+"/no use after changed historical data",port.snapshot)
            port.close()
            port=open_port()
            blocked(source+"/pending reconciliation survives service restart",port.snapshot)
            blocked(source+"/incremental cannot clear pending full reconciliation",port.sync)
            publish(next_rows)
            port.sync(full=True)
            check(source+"/complete original source history restores view",before,port.snapshot())
            history=next_rows+[event(5,"shared",3,"delete",None),event(6,"shared",3,"upsert","old"),
                               event(7,"next","unknown","upsert","x"),event(8,"next",4,"upsert","unsafe")]
            publish(history)
            check(source+"/delete and unknown barrier",{},(port.sync(),port.snapshot())[1])
            publish(history+[event(9,"next",5,"reconcile","checked")])
            sync=port.sync(full=True)
            check(source+"/reconcile native source",{"next":"checked"},port.snapshot())
            check(source+"/fresh full cursor",{source:9},sync["snapshot_vector"])
            check(source+"/durable health after 6 completed syncs",6,port.health()["synchronizations"])
            with closing(sqlite3.connect(projection.as_uri()+"?mode=ro",uri=True)) as witness:
                current=witness.execute("SELECT id,version,state FROM objects ORDER BY id").fetchall()
                check(source+"/independent deletion state",[("next",5,"active"),("shared",3,"deleted")],current)
                check(source+"/durable distinct seen cursors",8,witness.execute("SELECT count(*) FROM seen_events").fetchone()[0])
            actual[source]=dict(snapshot=port.snapshot(),health=port.health(),descriptor=port.describe(),current=current)
            lookup=port.credentials
            port.credentials=lambda _ref:None
            blocked(source+"/credential reference withdrawn before cache access",port.snapshot)
            port.credentials=lookup
            if source=="api":
                native["control"]["enabled"]=False
                blocked("api/source denial while materialized view exists",port.snapshot)
                native["control"]["enabled"]=True
            late=history+[event(9,"next",5,"reconcile","checked"),event(10,"next",6,"delete",None)]
            publish(late)
            check(source+"/independent pending watermark and tombstone depth", [9,1,1],
                  [port.health()[key] for key in ("cursor","pending_events","pending_tombstones")])
            check(source+"/new native tombstone propagated on view read",{},port.snapshot())
            if source=="api":
                def revoke_in_flight():
                    authority.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' "
                                      "AND source_key=%s AND entity_id='@feed/analyst'",(source,))
                publish(late+[event(11,"another",1,"upsert","hidden")])
                native["control"]["on_read"]=revoke_in_flight
                blocked("api/authority revoked before checkpoint commit",port.sync)
                native["control"]["on_read"]=None
                with closing(sqlite3.connect(projection.as_uri()+"?mode=ro",uri=True)) as witness:
                    check("api/in-flight denial rolls back source cursor",10,witness.execute("SELECT max(cursor) FROM checkpoints").fetchone()[0])
                    check("api/in-flight denial rolls back native row",0,witness.execute("SELECT count(*) FROM objects WHERE id='another'").fetchone()[0])
            bind(2,False)
            check(source+"/new epoch no implicit cache",{},port.snapshot())
            check(source+"/unknown deletions health","unknown_deletions",port.sync()["health"])
            check(source+"/unknown deletion cannot satisfy current hard fact",{},port.snapshot())
            authority.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' "
                              "AND source_key=%s AND entity_id='@feed/analyst'",(source,))
            blocked(source+"/current grant required",port.snapshot)
            port.close()
        check("three adapters return the same normalized results",1,len({json.dumps(v["snapshot"],sort_keys=True) for v in actual.values()}))
        check("HTTP source used real delegated reads",True,len(requests)>0 and all(r["authorized"] for r in requests))
        (out/"source-requests.json").write_text(json.dumps(requests,indent=2),encoding="utf8")
    (out/"observations.json").write_text(json.dumps(actual,indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(c)+"\n" for c in checks),encoding="utf8")
    print(len(checks))


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
