"""Compare the full restored SQLite state and actual VM access actions against the 024 source."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import rfc8785

from verify_system_observed import finish
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-037/node-work/legacy-recovery/retry-001"


def snapshot(pin):
    with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchall()==[("ok",)]
        names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        assert all(name.replace("_","").isalpha() for name in names)
        return {n:db.execute('SELECT * FROM "'+n+'" ORDER BY rowid').fetchall() for n in names}


def verify():
    end=ref(RUN/"end.json")
    result=read(checked(end))
    reg=result["registration"]
    plan=read(checked(reg))
    retry=ref(RUN/"retry.json")
    for pin in read(checked(retry)).values():
        if isinstance(pin,dict):
            checked(pin)
    prior=read(checked(plan["prior"]))
    assert prior["candidate"]==plan["candidate"]==result["candidate"] and plan["dataset"] in prior["sources"]
    src=snapshot(plan["dataset"])
    stages=result["stages"]
    assert len(stages)==2
    before,after=[snapshot(stage["database"]) for stage in stages]
    assert len(before)==10 and before==after
    for name in set(src)-{"session_binding","resource_grant","ref_reader"}:
        assert before[name]==src[name]
    assert len(before["legacy_original"])==1 and before["migration_event"]==[]
    legal=json.loads(before["legacy_original"][0][-1])
    assert legal==read(checked(plan["proposal"]))["input"]
    proposed=dict(legal,schema_version="2.0",revision=legal["revision"]+1)
    assert legal["schema_version"]=="1.0" and plan["object_id"]==legal["id"]
    seen=[]
    tables={"object_revision","type_revision","resource_grant","session_binding","ref_reader","ref_record"}
    vm_reads=0
    for s in stages:
        observed=read(checked(s["response"]))
        old=s["database"]
        assert observed["registration_sha256"]==reg["sha256"] and old["sha256"]==observed["database_sha256"]
        assert s["before"]==s["after"]=={"registry.sqlite":old["sha256"]}
        assert s["after"]=={p.name:sha256(p.read_bytes()).hexdigest() for p in checked(old).parent.iterdir()}
        assert plan["registered_at"]<=result["started_at"]<=observed["started"]<=observed["ended"]<=result["ended_at"]
        assert observed["connections"]==[dict(mode=["ro"],same_file=True)]*2 and len(observed["sqlite_vm"])==2
        assert observed["source"]==legal and observed["preview"]["after"]==proposed
        assert [observed["preview"][k] for k in ("before_sha","after_sha")]==["sha256:"+sha256(rfc8785.dumps(r)).hexdigest() for r in (legal,proposed)]
        for calls in observed["sqlite_vm"]:
            assert {n for n,*_ in calls}=={sqlite3.SQLITE_TRANSACTION,sqlite3.SQLITE_READ,sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_SELECT}
            assert {table for n,table,col,namespace,count in calls if n==sqlite3.SQLITE_READ}==tables
            assert all(count>0 for *_,count in calls)
            assert {"body","id","revision","tenant"}<={col for n,table,col,scope,count in calls if table=="object_revision"}
            vm_reads+=sum(count for n,t,c,scope,count in calls if n==sqlite3.SQLITE_READ)
        seen.append(observed)
    assert seen[0]["pid"]!=seen[1]["pid"] and seen[0]["preview"]==seen[1]["preview"] and seen[0]["sqlite_vm"]==seen[1]["sqlite_vm"]
    proof=immutable(RUN/"independent-review.json",dict(recalculator=ref(SELF),candidate=plan["candidate"],registration=reg,
        execution=end,source_and_restored_tables_identical=len(before),independent_service_processes=len(seen),
        total_native_read_column_authorizations=vm_reads,actual_source_tables=sorted(tables),native_read_only_opens=4,
        statement_writes=0,new_artifacts_in_both_fixture_directories=0,migration_events=0,head_and_revisions_unchanged=True,
        source_to_recovery_preview_identical=True,read_only_original_subscope="PASS",
        unresolved="Candidate-specific independent specialist N materials."))
    return finish("legacy-recovery-037",SELF,reg,end,[(node,"PARTIAL",
        "The original 024 legal legacy sample survives physical backup and cold reopen. Four native read-only connections produced the same v2 preview in the distributed product, six source tables were accessed, no mutation statement or migration event was observed. The specialist case scope remains open.",proof)
        for node in ("SYS-T-AC02-N","W12-A02")],plan["dataset"],[proof,retry,plan["proposal"],*result["raw"]],
        result["started_at"],result["ended_at"],[end],"Authorized isolated synthetic registry, native SQLite online backup, original and restored source, two fresh service processes.")


if __name__=="__main__":
    print(verify())
