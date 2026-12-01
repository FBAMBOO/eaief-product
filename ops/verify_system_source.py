"""Read the independent source fixture, product responses and physical receiver ledger."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, read, ref, checked, save

def db_rows(file, query):
    with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        assert conn.execute("pragma integrity_check").fetchone()==("ok",)
        return [list(row) for row in conn.execute(query)]

def verify():
    folder=OUT.parent/"source-identity/attempt-003"
    register=ref(folder/"registration.json")
    execution=ref(folder/"end.json")
    plan,end=read(checked(register)),read(checked(execution))
    assert end["registration"]==register
    audit=read(checked(end["audit"]))
    assert audit["consumed"].keys() == plan["limits"].keys() and all(v<=plan["limits"][k] for k,v in audit["consumed"].items())
    for link in plan["inputs"].values():
        checked(link)
    raw=audit["raw"]
    entries=[read(checked(k)) for k in raw]
    assert len(entries)==16 and len({e["action"] for e in entries})==16
    start = plan["from"]
    stop = end["ended_at"]
    assert plan["created_at"]<=start<=entries[0]["began"] and stop<=plan["until"]
    assert all(start<=r["began"]<=r["ended"]<=stop for r in entries)
    results=[e["response"] for e in entries]
    expected=plan["expected"]
    for n,k in ((2,"east_before"),(4,"west_before"),(7,"east_after_deletion"),(9,"west_after"),(12,"west_incomplete")):
        assert results[n-1]==expected[k]
    assert results[12]["status"]==expected["east_revoked"]
    assert [r["effect"] for r in results[13:]]==expected["receipt_states"]
    source=read(folder/"source-authority.json")
    assert source["source_requests_after_ordinary_denial"]-source["source_requests_at_revocation"]==expected["extra_calls_after_revoke"]==0
    native=next(folder.rglob("native.sqlite")); receiver=next(folder.rglob("receiver.sqlite"))
    native_rows=db_rows(native,"SELECT cursor,tenant,id,version,kind,value FROM changes ORDER BY cursor")
    assert native_rows==source["native_changes"] and len(native_rows)==4
    physical=db_rows(receiver,"SELECT * FROM observations")
    assert len(physical)==expected["unique_actual_reads"]==1 and physical==read(folder/"receiver-authority.json")["after"]
    denied_ms=(datetime.fromisoformat(entries[12]["ended"])-datetime.fromisoformat(entries[12]["began"])).total_seconds()*1000
    assert source["grants_withdrawn"]==1 and source["endpoint"]["host"]=="127.0.0.1"
    extras=[ref(folder/n) for n in ("source-authority.json","receiver-authority.json")]+[ref(native),ref(receiver)]
    binding={"candidate":plan["inputs"]["candidate"],"dataset":plan["inputs"]["dataset"],"runner":plan["inputs"]["runner"],
        "raw":raw+extras,"registered_at":plan["created_at"],"started_at":entries[0]["began"],"ended_at":stop,
        "window_sources":[register,execution],"isolation":plan["isolation"],"data_origin":plan["data_origin"]}
    return save("source",dict(revision="CR-F2-005",candidate_sha256=plan["baseline_sha256"],registration=register,execution=execution,
        recalculator=ref(Path(__file__).resolve()),run_binding=binding,nodes={"CHECK-P02":{"status":"PARTIAL","criteria":{
        "P02.1":"16 operations on two synthetic tenants. Reference read after the one withdrawal denied; other prescribed write/publish/transfer routes have no observation in this trial.",
        "P02.2":"1/1 ordinary refusal retained with timing and reason; all other route-specific audit records remain outside this run.",
        "P02.3":"Native calls before and after the denied new read both 5. No post-withdrawal additional read sent.",
        "P02.4":"4 upstream changes and 1 physical CLI receiver record reconciled separately; repeated receipt inquiry created 0 new reads.",
        "P02.5":f"Single refused read round-trip was {denied_ms:.3f} ms; policy P95 across the required population still needs a policy timing series."}}}))

if __name__=="__main__":
    print(verify())
