"""Exercise source-bound catalog ingestion, historical readback and live reauthorization."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import secrets
from concurrent.futures import ThreadPoolExecutor

root=Path(__file__).resolve().parents[2]
inputs, pg, out=[Path(value).resolve() for value in sys.argv[1:]]
sys.path[:0]=[str(root/"src"),str(Path(__file__).resolve().parent)]
from source_fixture import claim, pin, provision, publish


def run():
    from eaief.catalog import Catalog
    from eaief.storage import LocalTenantStore
    from psycopg import sql
    out.mkdir(parents=True,exist_ok=False)
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    results=[]
    def check(case, want, got):
        row=dict(case=case,expected=want,actual=got,passed=got==want)
        results.append(row)
        if got!=want:
            raise AssertionError(row)
    def refused(case, action):
        try:
            action()
        except (PermissionError, ValueError):
            check(case,True,True)
            return
        check(case,True,False)
    protocol=json.loads((root/"evidence/W04-T01/preparation-001/protocol.json").read_bytes())
    with provision(root,inputs,pg,out) as (clients,admin,observer,registry_db):
        def client(tenant,source):
            registry,store,refs=clients[tenant]
            return Catalog(store,registry,refs[source])
        a=client("site_east","sql")
        file=client("site_east","file")
        b=client("site_west","sql")
        for port,tenant,source,version,row in [
            (a,"site_east","sql",1,claim(1,1,1,known_end=5)),
            (a,"site_east","sql",2,claim(2,2,5)),
            (a,"site_east","sql",3,claim(3,3,5,start=10,end=20)),
            (file,"site_east","file",1,claim(2,1,5)),
            (b,"site_west","sql",1,claim(9,1,5))]:
            publish(admin,tenant,source,"same",row)
            port.capture("same",version)
        snapshot=a.snapshot("same")
        for frozen in protocol["frozen_expectations"]:
            name=frozen["case"]
            if name.startswith("bitemporal/"):
                _,valid,known=name.split("/")
                got=a.resolve("same","amount",int(valid),int(known))
                check(name,frozen["expected"],[got["value"]] if got["status"]=="fact" else [])
        check("different source same key",2,file.resolve("same","amount",6,6)["value"])
        check("different tenant same key",9,b.resolve("same","amount",6,6)["value"])
        check("explicit catalog metric only","unavailable",a.resolve("same","unmapped",6,6)["status"])
        check("same capture retry",snapshot,a.capture("same",2))
        with ThreadPoolExecutor(max_workers=4) as workers:
            check("concurrent capture retries", [snapshot]*8,list(workers.map(lambda _:a.capture("same",1),range(8))))
        with clients["site_east"][1]._session() as db:
            check("role not owner or bypass",(False,False),db.execute("""SELECT rolsuper,rolbypassrls
                    FROM pg_roles WHERE rolname=current_user""").fetchone())
            check("cross tenant enumeration",0,db.execute("SELECT count(*) FROM eaief_catalog.captured WHERE tenant='site_west'").fetchone()[0])
        for case,row in [("inverted",claim(11,1,0,start=8,end=4)),("unknown_active",claim(11,1,0,active=None)),
                         ("schema_drift",claim(11,1,0,field="unknown"))]:
            publish(admin,"site_east","sql",case,row)
            refused(case,lambda:a.capture(case,1))
        publish(admin,"site_east","sql","same",claim(4,4,9,start=4,end=8))
        a.capture("same",4)
        conflict=a.resolve("same","amount",6,10)
        check("two currently verified refs","conflict",conflict["status"])
        check("overlap cannot become fact",True,conflict["status"]!="fact")
        check("both independent evidence references",[2,4],sorted(i["version"] for i in conflict["candidates"]))
        check("earlier snapshot revision still reproducible",2,a.resolve("same","amount",6,10,snapshot=snapshot)["value"])
        admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND source_key='sql' AND revision=2")
        check("withdraw one overlapping claim",4,a.resolve("same","amount",6,10)["value"])
        check("withdrawn historic snapshot denied","unavailable",a.resolve("same","amount",6,10,snapshot=snapshot)["status"])
        publish(admin,"site_east","sql","unverified",claim(172,1,1),attested=False)
        a.capture("unverified",1)
        check("independent attestation missing","degraded",a.resolve("unverified","amount",1,1)["status"])
        check("unverified cannot become fact",True,a.resolve("unverified","amount",1,1)["status"]!="fact")
        new_secret=secrets.token_urlsafe(24)
        admin.execute(sql.SQL("ALTER ROLE site_east PASSWORD {}").format(sql.Literal(new_secret)))
        with LocalTenantStore(port=admin.info.port,database=admin.info.dbname,login="site_east",password=new_secret) as reopened:
            reloaded=Catalog(reopened,clients["site_east"][0],clients["site_east"][2]["sql"])
            check("separate new login reopens original revision",4,reloaded.resolve("same","amount",6,10)["value"])
        publish(admin,"site_east","sql","same",claim(None,5,15,active=False))
        check("source tombstone before next ingestion","unavailable",a.resolve("same","amount",6,10)["status"])
        check("old snapshot also observes live tombstone","unavailable",a.resolve("same","amount",6,5,snapshot=snapshot)["status"])
        a.capture("same",5)
        check("tombstone survives ingestion","unavailable",a.resolve("same","amount",6,10)["status"])
        refused("tenant cannot supply a foreign source ref",lambda:Catalog(clients["site_west"][1],clients["site_east"][0],
                      clients["site_east"][2]["sql"]).resolve("same","amount",6,10))
        stolen_snapshot=dict(snapshot,entity="foreign")
        refused("snapshot identity drift",lambda:a.resolve("same","amount",6,10,snapshot=stolen_snapshot))
        with sqlite3.connect(registry_db) as state:
            state.execute("UPDATE ref_record SET revoked=1 WHERE tenant='site_east' AND id='sql'")
        refused("registry revocation denies subsequent read",lambda:a.resolve("same","amount",2,4))
        check("unaffected tenant still authorized",9,b.resolve("same","amount",6,6)["value"])
        stored=observer.execute("""SELECT tenant::text,source_key,entity_id,revision,body
            FROM eaief_catalog.captured ORDER BY tenant,source_key,entity_id,revision""").fetchall()
        check("persisted revisions on separate connection",8,len(stored))
        assert all(x[4]["version"]==x[3] for x in stored)
        (out/"postgres-observer.json").write_text(json.dumps(stored,indent=2),encoding="utf8")
        (out/"snapshot.json").write_text(json.dumps(snapshot,indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in results),encoding="utf8")
    return len(results)


if __name__=="__main__":
    print(run())
