"""Read two independent source offsets across late corrections and a fresh catalog handle."""
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory,gettempdir


def run(home,out,contract):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog")]
    from eaief.catalog import Catalog
    from source_fixture import claim,provision,publish
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(dir=home) as folder,provision(home,home/".runtime/verified",pg,Path(folder)) as (clients,admin,observer,_):
        reg,store,refs=clients["site_east"]
        def reader(name):return Catalog(store,reg,refs[name])
        cases={}
        for name,first,second in (("sql",11,13),("file",21,24)):
            port=reader(name)
            publish(admin,"site_east",name,"case-period",claim(first,1,1,start=1,end=10,known_end=12))
            port.capture("case-period",1)
            early=port.snapshot("case-period")
            publish(admin,"site_east",name,"case-period",claim(second,2,12,start=1,end=10))
            port.capture("case-period",2)
            reopened=reader(name)
            replay=reopened.capture("case-period",2)
            before=reopened.resolve("case-period","amount",3,11)
            after=reopened.resolve("case-period","amount",3,12)
            past=reopened.resolve("case-period","amount",3,11,snapshot=early)
            edge=reopened.resolve("case-period","amount",10,30)
            assert [v.get("value") for v in (before,after,past,edge)]==[first,second,first,None]
            invalid=claim(second,1,10)
            invalid["valid_until"]=None
            publish(admin,"site_east",name,"unknown-period",invalid)
            try: reopened.capture("unknown-period",1)
            except (ValueError,PermissionError) as error: denied=str(error)
            else: raise AssertionError("Unknown effective boundary admitted")
            cases[name]=dict(before=before,after=after,replay=replay,early=early,frozen=past,edge=edge,unknown=denied)
        rows=observer.execute("SELECT source_key,ordinal,revision,source_digest FROM eaief_catalog.captured WHERE entity_id='case-period' ORDER BY source_key,ordinal").fetchall()
        assert [(r[0],r[1],r[2]) for r in rows]==[(k,i,i) for k in ("file","sql") for i in (1,2)]
        (out/"native.json").write_text(json.dumps(dict(cases=cases,durable_source_versions=rows),indent=2),"utf8")


if __name__=="__main__":run(*map(Path,sys.argv[1:]))
