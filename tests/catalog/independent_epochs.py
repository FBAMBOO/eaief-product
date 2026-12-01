"""Exercise a three-source, two-tenant audit panel through the product catalog."""
from pathlib import Path
import json
import os
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(Path(__file__).resolve().parent)]
from source_fixture import claim, provision, publish
from eaief.catalog import Catalog


def run(inputs,pg,out):
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    observed=[]
    def check(name,actual,expected):
        observed.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
    with provision(ROOT,inputs,pg,out,mappings={"v":"descriptor"}) as (clients,authority,inspector,_):
        catalogs=[]
        for tenant,source,value in (("site_east","file","old description"),("site_east","api","api value"),
                                    ("site_west","file","west only")):
            reg,store,refs=clients[tenant]
            port=Catalog(store,reg,refs[source]);catalogs.append(port)
            first=claim(value,1,10,field="v")
            if tenant=="site_east" and source=="file":
                first.pop("known_until")  # This source closes an implicit interval at the next correction.
            publish(authority,tenant,source,"same",first)
            port.capture("same",1)
            check(tenant+source,port.resolve("same","descriptor",0,10)["value"],value)
        primary=catalogs[0];snap=primary.snapshot("same")
        publish(authority,"site_east","file","same",claim("corrected",2,20,field="v"))
        primary.capture("same",2)
        check("before-correction",primary.resolve("same","descriptor",0,19)["value"],"old description")
        check("at-correction",primary.resolve("same","descriptor",0,20)["value"],"corrected")
        check("pinned-view",primary.resolve("same","descriptor",0,20,snapshot=snap)["value"],"old description")
        for port in catalogs[1:]:
            try:
                port.resolve("same","descriptor",0,20,snapshot=snap)
            except ValueError as error:
                check("foreign snapshot",str(error),"Foreign or changed snapshot")
            else:
                check("foreign snapshot","accepted","rejected")
        publish(authority,"site_east","file","same",claim(None,3,30,active=False,field="v"))
        hidden=primary.resolve("same","descriptor",0,19,snapshot=snap)
        check("uncaptured-tombstone-suppresses-historical-value","value" in hidden,False)
        check("other-source-independent",catalogs[1].resolve("same","descriptor",0,30)["value"],"api value")
        check("distinct-tenant-independent",catalogs[2].resolve("same","descriptor",0,30)["value"],"west only")
        publish(authority,"site_east","api","same",claim("second open interval",2,20,field="v"))
        catalogs[1].capture("same",2)
        conflict=catalogs[1].resolve("same","descriptor",0,30)
        check("two explicitly open intervals",[conflict["status"],len(conflict["candidates"])],["conflict",2])
        check("independent-source-history",inspector.execute(
            "SELECT count(*) FROM eaief_catalog.source_evidence WHERE entity_id='same'").fetchone()[0],6)
    (out/"checks.json").write_text(json.dumps(observed,indent=2),encoding="utf8")
    if not all(r["passed"] for r in observed):
        raise AssertionError([r["case"] for r in observed if not r["passed"]])
    print(len(observed))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
