"""Independent native readbacks for the telemetry and partition adapters."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"tests/sources")]
from scoped_fixture import scoped_fixture
from adapters.source.class_12 import open_source
from adapters.source.class_13 import EventStream
from adapters.source.scoped import Unavailable


def run(inputs,pg,stage,kind,attempt):
    node="W04-"+kind
    folder=root/"evidence"/node
    out=folder/stage
    data=out/"extra"
    data.mkdir()
    is_trace=kind=="S12"
    native=data/("telemetry.sqlite" if is_trace else "stream.sqlite")
    table="trace_revision" if is_trace else "partition_revision"
    checks=[]
    def check(case,want,got):
        checks.append(dict(case=case,expected=want,actual=got,passed=want==got))
    def denied(call):
        try:call()
        except Unavailable:return True
        return False
    with sqlite3.connect(native) as write:
        write.execute(f"CREATE TABLE {table}(tenant,source_key,revision INTEGER,body BLOB)")
    policy={"sensitivities":["fixture-visible"]} if is_trace else {"topic":"audit-v2","partitions":[1],"max_batch":2}
    with scoped_fixture(inputs,pg,data,kind,policy=policy) as (cat,ledger,set_grant,_,_):
        port=(open_source if is_trace else EventStream)(cat,data)
        def seed(key,doc,rev=1):
            raw=json.dumps(doc,sort_keys=True,ensure_ascii=False).encode()
            with sqlite3.connect(native) as write:
                write.execute(f"INSERT INTO {table} VALUES(?,?,?,?)",("site_east",key,rev,raw))
            ledger.event("site_east",key,rev,{"native_sha256":sha256(raw).hexdigest()},acl=["analyst"])
        if is_trace:
            ev=lambda i,t,k:dict(id=i,event_time=t,kind=k)
            body=dict(trace="group-9",offset=83,sensitivity="fixture-visible",sampled=True,
                      events=[ev("m",1,"metric"),ev("z",1,"log"),ev("m",1,"metric"),ev("a",0,"trace")])
            seed("series",body)
            response=port.call("read","series")
            check("independent ordering of ties and deduplication",["a","m","z"],response["events"])
            check("sampled remains incomplete","incomplete",response["coverage"])
            check("bounded non-business status","unknown",response["business_effect"])
            seed("bad",dict(body,events=[ev("m",1,"log"),ev("m",1,"metric")]))
            check("same event ID with conflicting kind rejected",True,denied(lambda:port.call("fetch","bad")))
            check("bad row hidden from search",["series"],sorted(port.call("search")))
            with sqlite3.connect(native) as write:
                write.execute(f"UPDATE {table} SET body=? WHERE source_key='series'",(b'{}',))
            check("changed source bytes rejected immediately",True,denied(lambda:port.call("fetch","series")))
        else:
            def evt(offset,key,value,*,mid=None,delete=False):
                return dict(offset=offset,key=key,value=value,id=mid or str(offset),delete=delete)
            first=evt(0,"k",3)
            second=evt(1,"q",7)
            third=evt(2,"k",None,delete=True)
            def batch(*msgs):return dict(topic="audit-v2",partition=1,messages=list(msgs))
            seed("segment",batch(first,second,third))
            a=port.consume("segment")
            check("bounded first transaction",[1,{"k":3,"q":7}],[a["committed_ack"],a["objects"]])
            b=EventStream(cat,data).consume("segment")
            check("restart applies tombstone",[2,{"q":7}],[b["committed_ack"],b["objects"]])
            with sqlite3.connect(ledger.path) as direct:
                raw_before=direct.execute("SELECT state FROM consumer").fetchone()[0]
            check("independent source ack row",2,json.loads(raw_before)["checkpoint"])
            seed("segment",batch(evt(3,"q",7,mid="1"),evt(4,"q",6,mid="2")),2)
            check("conflicting message id rolls back preceding duplicate",True,denied(lambda:port.consume("segment")))
            with sqlite3.connect(ledger.path) as direct:
                check("no partial commit across conflict",True,raw_before==direct.execute("SELECT state FROM consumer").fetchone()[0])
            seed("segment",batch(evt(3,"q",7,mid="1"),evt(4,"q",None,delete=True)),3)
            c=port.consume("segment")
            check("repair and deduplicate across revisions",[4,{}],[c["committed_ack"],c["objects"]])
            seed("alternate-segment",batch(first,second,third))
            alias=port.consume("alternate-segment")
            check("one consumer cannot reapply acknowledged offsets on second locator for same native topic partition",0,alias["applied"])
        set_grant(2,False)
        check("all native reads denied after actual source delegation withdrawn",True,denied(lambda:port.call("changes")))
    h=lambda x:sha256(x.read_bytes()).hexdigest()
    subject=folder/attempt/"manifest.json"
    manifest=json.loads(subject.read_bytes())
    replay=json.loads((out/"replay/manifest.json").read_bytes())
    check("all exact component bytes bound",True,all(h(root/p)==v for p,v in manifest["components"].items()))
    check("all archive inputs bound",True,all(h(inputs/p)==v for p,v in manifest["inputs"].items()))
    check("all native producer bytes bound",True,all(h(subject.parent/p)==v for p,v in manifest["evidence"].items()))
    check("independent trace suite",manifest["assertions"],replay["passed"])
    results=data/"checks.json"
    results.write_text(json.dumps(checks,indent=2),encoding="utf8")
    review=dict(node_id=node,subject_path=subject.relative_to(root).as_posix(),subject_sha256=h(subject),
                producer_id=manifest["producer_id"],reviewer_id="Codex /root/baselines",reviewed_at=datetime.now(timezone.utc).isoformat(),
                status="ACCEPTED" if all(x["passed"] for x in checks) else "REWORK",replay=replay["passed"],
                independent_checks=len(checks),failures=[x for x in checks if not x["passed"]],
                raw={p.relative_to(root).as_posix():h(p) for p in sorted(out.rglob("*")) if p.is_file()},
                scope="Local native registry, scoped PG authority, independent raw SQLite receipts; no enterprise qualification.")
    (out/"review.json").write_text(json.dumps(review,indent=2),encoding="utf8")
    print(node,review["status"],review["failures"])


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),*sys.argv[3:])
