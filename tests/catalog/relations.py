"""Direct cross-source relations, root evidence and durable dependent-state replay."""
import json
import os
from pathlib import Path
import sqlite3
import sys

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/"src"),str(Path(__file__).resolve().parent)]
from eaief.catalog import Catalog
from eaief.relations import Relations
from source_fixture import claim,provision,publish


def run(inputs,pg,out):
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    traces={}
    def check(case,want,got):
        check=dict(case=case,expected=want,actual=got,passed=want==got)
        checks.append(check)
        if not check["passed"]:raise AssertionError(check)
    def check_rejection(case,call):
        try:call()
        except (ValueError,PermissionError):check(case,True,True);return
        check(case,True,False)
    with provision(root,inputs,pg,out,mappings={"claim":"relation","resolved":"mapping"}) as (clients,admin,observer,_):
        def catalogs(tenant):
            reg,store,refs=clients[tenant]
            return {n:Catalog(store,reg,v) for n,v in refs.items()}
        cs=catalogs("site_east")
        west=catalogs("site_west")
        handles={n:cs[n] for n in ("file","sql")}
        check_rejection("cross-tenant catalogs refused",lambda:Relations({"file":cs["file"],"sql":west["sql"]},out/"denied.sqlite","none"))
        def fact(src,entity,value,revision=1,when=1,*,tenant="site_east",field="claim",authorized=True,active=True):
            row=claim(value,revision,when,end=40,field=field,active=active)
            del row["known_until"]
            return publish(admin,tenant,src,entity,row,authorized=authorized)
        terms=dict(name="Net",unit="USD",grain="account-month",domain="Finance")
        original=dict(**terms,identity={"namespace":"ontology","id":"account-alpha"},value=10)
        first=fact("file","alpha",original)
        mirror=dict(original,origin={"source":"file","entity":"alpha","sha256":first})
        mirror_hash=fact("sql","copy",mirror)
        fact("sql","units",dict(original,unit="hour"))
        fact("sql","other-grain",dict(original,grain="line"))
        fact("sql","other-domain",dict(original,domain="Payroll"))
        fact("file","alpha",dict(original,value=1000),tenant="site_west")
        def target(src,entity,sha,canonical):
            key="@mapping/"+json.dumps([src,entity],separators=(",",":"))
            rev=fact("api",key,dict(source_sha256=sha,canonical=canonical),field="resolved")
            cs["api"].capture(key,1)
            return rev
        target("file","alpha",first,"account-alpha")
        target("sql","copy",mirror_hash,"account-alpha")
        profiles=("none","partial","mature")
        services={p:Relations(handles,out/"relation-state.sqlite",p,None if p=="none" else cs["api"]) for p in profiles}
        def evaluate(s,use="report"):
            return s.evaluate(use,"Net","USD","account-month","Finance",8,30)
        for p,s in services.items():
            for src,e in (("file","alpha"),("sql","copy"),("sql","units"),("sql","other-grain"),("sql","other-domain")):
                s.observe(src,e,1)
            r=evaluate(s)
            check(p+"/native and mirrored root",[first],r["roots"])
            check(p+"/two physically independent attestations",[first,mirror_hash],sorted([w["sha256"] for w in r["witnesses"]],key=lambda h:h!=first))
            check(p+"/unit/grain/domain/tenant qualified",["candidate",10,False],[r["status"],r["value"],r["published"]])
            check(p+"/current reverse consumer",["report"],s.reverse("file","alpha"))
            check(p+"/mapping probes",0 if p=="none" else 2,len(r["probes"]))
        variant=fact("file","same-name",dict(original,identity={"namespace":"source-local","id":"person-B"}))
        for p,s in services.items():
            s.observe("file","same-name",1)
            check(p+"/new evidence invalidates existing consumer",{"invalidated":1},s.monitor()["statuses"])
            r=evaluate(s)
            check(p+"/homonymous independent identity",["conflict",None,"source_steward",False,2],
                  [r["status"],r["value"],r["review_role"],r["published"],len(r["roots"])])
            if p!="none":
                check(p+"/unmapped candidate retained",True,any(x["status"]!="fact" for x in r["probes"]))
        target("file","same-name",variant,"account-alpha")
        for p,s in services.items():
            check(p+"/authorized exact mapping enables disambiguation","conflict" if p=="none" else "candidate",evaluate(s)["status"])
        fact("file","same-name",None,2,7,active=False)
        second=fact("file","alpha",dict(original,value=25),2,6)
        for p,s in services.items():
            s.observe("file","same-name",2)
            s.observe("file","alpha",2)
            r=evaluate(s)
            check(p+"/old copy no longer supplies root or value",[25,[second]],[r["value"],r["roots"]])
            check(p+"/old temporal report still resolves old revision",10,s.evaluate("old","Net","USD","account-month","Finance",8,3)["value"])
            s.close()
            services[p]=Relations(handles,out/"relation-state.sqlite",p,None if p=="none" else cs["api"])
            check(p+"/reopen independent reference",["old","report"],services[p].reverse("file","alpha"))
        admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND source_key='file' AND entity_id='alpha'")
        for p,s in services.items():
            r=evaluate(s)
            check(p+"/live source grant withdrawn across restarts",["no_evidence",None,[]],[r["status"],r["value"],r["roots"]])
            check(p+"/unneeded relationship has no old dependency",False,"report" in s.reverse("file","alpha"))
            check(p+"/persisted invalidation from current authorization",True,any(v[1]=="source_or_mapping_changed" for v in s.monitor()["invalidations"]))
            traces[p]=s.monitor()
            s.close()
        source_rows=observer.execute("SELECT tenant,source_key,entity_id,revision,source_digest,attested,authorized FROM eaief_catalog.source_evidence ORDER BY 1,2,3,4,5").fetchall()
        check("independent PG actual source withdrawal",2,len([x for x in source_rows if x[2]=="alpha" and x[6] is False]))
    with sqlite3.connect(out/"relation-state.sqlite") as ref:
        check("all 3 scoped profiles write independent reverse ledger",3,ref.execute("SELECT count(DISTINCT ns) FROM invalidations").fetchone()[0])
    (out/"checks.jsonl").write_text("".join(json.dumps(x)+"\n" for x in checks),encoding="utf8")
    (out/"pg-source-observer.json").write_text(json.dumps(source_rows,indent=2),encoding="utf8")
    (out/"service-monitor.json").write_text(json.dumps(traces,indent=2),encoding="utf8")
    print(len(checks))


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
