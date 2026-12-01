"""Exercise a late lower revision and duplicate deliveries through the public catalog."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory,gettempdir


def run(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog")]
    from eaief.catalog import Catalog
    from source_fixture import claim,provision,publish
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    records={}
    with TemporaryDirectory(dir=home) as scratch,provision(home,home/".runtime/verified",pg,Path(scratch)) as (clients,admin,observer,_):
        registry,store,refs=clients["site_east"]
        for source,low,high in (("sql",11,13),("file",21,24)):
            def reader():return Catalog(store,registry,refs[source])
            entity="late-revision"
            port=reader()
            high_hash=publish(admin,"site_east",source,entity,claim(high,2,12,start=1,end=10))
            port.capture(entity,2)
            before=port.snapshot(entity)
            low_hash=publish(admin,"site_east",source,entity,claim(low,1,1,start=1,end=10,known_end=12))
            reopened=reader()
            reopened.capture(entity,1)
            current=reopened.snapshot(entity)
            for rev in (2,1):
                reader().capture(entity,rev)
            reopened=reader()
            assert reopened.snapshot(entity)==current
            def at(day,known,handle=None):
                return reopened.resolve(entity,"amount",day,known,snapshot=handle)
            results=[at(3,11,before),at(3,12,before),at(3,11),at(3,12),at(10,14)]
            assert [r.get("value") for r in results]==[None,high,low,high,None]
            invalid=claim(low,1,1)
            invalid["valid_until"]=None
            publish(admin,"site_east",source,"unknown-end",invalid)
            try:
                reopened.capture("unknown-end",1)
            except ValueError as exc:
                error=str(exc)
            else:
                raise ValueError("Unknown bound accepted")
            rows=observer.execute("SELECT ordinal,revision,source_digest,body FROM eaief_catalog.captured WHERE source_key=%s AND entity_id=%s ORDER BY ordinal",(source,entity)).fetchall()
            assert [list(r[:3]) for r in rows]==[[1,2,high_hash],[2,1,low_hash]]
            records[source]=dict(before=before,current=current,reopened=reopened.snapshot(entity),ordered_source_rows=rows,queries=results,unknown=error)
    (out/"native.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),"utf8")


if __name__=="__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]))
