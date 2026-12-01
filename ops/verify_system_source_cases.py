"""Check HTTP observations and open each physical source ledger to verify replay and tenant-local deletion."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import OUT, ref, read, checked, connection, finish

def verify():
    d=OUT.parent/"source-acceptance/run-001"
    reg,end=ref(d/"protocol.json"),ref(d/"execution.json")
    p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and p["candidate"]==e["candidate"]
    responses=[r["actual"] for r in read(d/"http/checks.json") if r["case"]=="T-AC02-P"]
    assert responses==[[200,"1.0","S02","metadata_only"],[200,"2.0","S02","metadata_only"],[200,"valid"],[422,"INVALID_SCHEMA"],[422,"VERSION_UNSUPPORTED"],[422,"VERSION_UNSUPPORTED"],[403,{"status":"unavailable"}],[200,200,["capacity-plan","resource-report"],["site_east"]],["event","id","revision","tenant","type"],["source","egress"],["capacity-plan","resource-report","west-asset"],True]
    native=read(d/"http/native.json")
    assert sorted(native["source_rows"])==[["site_east","capacity-plan",1],["site_east","resource-report",1],["site_west","west-asset",1]]
    assert native["durable_metadata_cache"] is False and native["source_sqlite_count"]==3
    channels={}
    for a in native["audit"]:
        if "request" in a:channels.setdefault(a["request"],set()).add(a["channel"])
    assert any({"source","egress"}<=s for s in channels.values())
    samples=read(d/"restart.json")
    assert {(s["tenant"],s["adapter"]) for s in samples}=={("site_east","api"),("site_east","sql"),("site_west","file")}
    for s in samples:
        stages=s["stages"];assert [z["stage"] for z in stages]==["create","change","replayed_watermark","tombstone","reopen_and_repeat"]
        assert stages[1]["storage"]==stages[2]["storage"] and stages[3]["storage"]==stages[4]["storage"]
        local=s["tenant"]=="site_east";last=stages[-1]["storage"]
        assert last["cursor"]==(5 if local else 4) and last["events"]==(3 if local else 2)
        assert stages[-1]["snapshot"]==({} if local else {"scoped-asset":"west-v2"})
        with connection(checked(s["checkpoint"])) as db:
            assert db.execute("select source,tenant,cursor from checkpoints").fetchall()==[(s["adapter"],s["tenant"],last["cursor"])]
            assert db.execute("select id,version,state,value from objects").fetchall()==list(map(tuple,last["current"]))
            assert db.execute("select count(*) from seen_events").fetchone()[0]==last["events"]
    proposal=read(d/"proposal.json");typed=proposal["typed"]
    assert (typed["epistemic_status"],typed["lifecycle_state"],typed["trust_assessment"]["status"])==("assertion","raw","unverified")
    assert typed["content"]==proposal["submitted"]["content"] and not proposal["heads_during_preview"]["migration_event"]
    with connection(d/"registry.sqlite") as db:
        assert db.execute("select count(*) from migration_event").fetchone()==(0,)
        assert db.execute("select count(*) from legacy_original").fetchone()==(1,)
        assert db.execute("select count(*) from information_revision").fetchone()==(1,)
    prev=read(d/"historical-N.json"); checked(prev["index"])
    for item in prev["origins"]:checked(item["source"])
    positive="Both HTTP versions negotiated metadata-only mode, two east references were returned from the physical catalog, invalid schema/version and bulk requests were denied, with no west rows or durable copy."
    replay="Three distinct checkpoints resumed independently. Replaying the watermark kept each revision invariant. Both east adapters retained the version-3 tombstone after reopening and west retained its separate live revision 2."
    missing="The legitimate legacy preview produced zero migrations. One typed raw proposal remained unverified. Previously indexed specialist observations have no fresh same-build execution."
    proof=ref(d/"http/checks.json");hist=ref(d/"historical-N.json")
    rows=[("SYS-T-AC02-P","PASS",positive,proof),("SYS-T-AC02-R","PASS",replay,ref(d/"restart.json")),("SYS-T-AC02-N","PARTIAL",missing,hist),("W12-A02","PARTIAL",missing,hist),("SIGN-AC02","PARTIAL",missing,hist)]
    return finish("source-case-016-r2",__file__,reg,end,rows,p["dataset"],e["raw"],e["started_at"],e["ended_at"],[reg,ref(d/"start.json"),end],"Isolated metadata HTTP, synthetic tenant-local sources and read-only physical checkpoint databases.")
if __name__=="__main__":print(verify())
