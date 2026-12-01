"""Measure adjacent business effective dates and stale requirement evidence in the same task."""
from contextlib import closing
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory,gettempdir


def measure(home,out,data):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(home/"tests/catalog")]
    from context_fixture import authority
    from source_fixture import claim,publish
    from eaief.gates.profiles import encoded
    inputs=home/".runtime/verified"
    case=next(v for v in json.loads(data.read_bytes()) if v["case"]=="2812b1e774dc20")
    task=case["case"]
    with TemporaryDirectory(dir=home) as scratch,authority(inputs,Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(scratch),[case]) as env:
        catalog=env["catalog"]
        entity="rate-for-"+task
        for revision,start,end,value in ((1,0,10,7),(2,10,20,9)):
            publish(env["db"],"site_east","file",entity,claim(value,revision,1,start=start,end=end,field="item"))
            catalog.capture(entity,revision)
        readings=[catalog.resolve(entity,"context_item",t,5) for t in (9,10,19,20)]
        assert [r.get("value") for r in readings]==[7,9,9,None]
        db=env["gate_db"]
        gate=env["gate"]
        gate.clock=lambda:100
        def current():return gate.evaluate(task,"G2")
        base=current()
        row=db.execute("SELECT document FROM task_specs WHERE task=? AND stage='G2'",(task,)).fetchone()
        spec=json.loads(row[0])
        atom=next(k for k,v in base["results"].items() if v["level"]=="hard" and v["status"]=="satisfied" and spec["evidence"].get(k))
        original=spec["evidence"][atom]
        for entry in original:entry["observed"]=-201
        db.execute("UPDATE task_specs SET serial=serial+1,document=? WHERE task=? AND stage='G2'",(encoded(spec),task))
        stale=current()
        assert stale["decision"]=="Blocked" and stale["results"][atom]["status"]!="satisfied"
        raw=dict(task=task,entity=entity,as_of=[9,10,19,20],known_at=5,records=readings,atom=atom,before=base,after=stale,
                 measurement_now=100,evidence_observed=-201,receiver_calls=len(env["receiver"]))
        assert raw["receiver_calls"]==0
        (out/"native.json").write_text(json.dumps(raw,indent=2),"utf8")


if __name__=="__main__":
    measure(*map(Path,sys.argv[1:]))
