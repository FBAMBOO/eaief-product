"""Observe each native disposable reference controller before the recovery harness removes it."""
from contextlib import closing,contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from assess_reference_admission import OUT, REV, REVIEWER, content, read, ref, write

HERE=OUT/"operations-004"
ORIGINAL=ROOT/"tests/deploy/review_recovery.py"
ENTRY="ENTRY-I-OPERATIONS"
TRIAL="TRIAL-I-OPERATIONS"
FIELDS={"live":"tenant,profile,revision,sha,epoch,serving_ref","history":"tenant,profile,revision,pin",
        "authority":"tenant,profile,role,actor,enabled","audit":"id,tenant,profile,actor,verb,revision,outcome",
        "recovery":"tenant,profile,ref,revision,pin,restorer,state,validator",
        "replay_anchor":"tenant,profile,ref,revision,pin","stages":"tenant,profile,rev,pin,verb"}


def run():
    target=HERE/"run-001"
    decision=read(HERE/(ENTRY+"-authorization.json"))
    grant=decision["grant"]
    def check():
        pointer=read(REV/"dispatch/current.json")["ledger"]
        state=json.loads(content(pointer))["nodes"][ENTRY]
        assert state["state"]=="ACCEPTED" and state["subject"]==decision["subject"]
        at=datetime.now(timezone.utc).isoformat()
        assert grant["from"]<=at<grant["until"]
        return dict(node_id=TRIAL,permit=ENTRY,target_sha256=grant["candidate"]["sha256"],checked_at=at,central_ledger=pointer,receipt=state["receipt"])
    before=check()
    target.mkdir(exist_ok=False)
    write(target/"start.json",before)
    oracle=read(HERE/"oracle.json")
    for pin in [*oracle["components"],oracle["driver"],grant["candidate"]]:
        content(pin)
    @contextmanager
    def native_capture():
        # This observes the unmodified harness' final native state before its usual temporary cleanup.
        with TemporaryDirectory(prefix="eaief-ops-004-") as directory:
            yield directory
            snapshots={}
            for path in sorted(Path(directory).iterdir()):
                with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                    assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
                    data={table:{"columns":cols.split(","),"rows":db.execute(f"SELECT {cols} FROM {table} ORDER BY rowid").fetchall()}
                          for table,cols in FIELDS.items()}
                profile=data["live"]["rows"][0][1]
                assert profile not in snapshots
                snapshots[profile]=data
            assert set(snapshots)=={"local","private","public","hybrid"}
            write(target/"native-snapshots.json",snapshots)
    exercise=runpy.run_path(str(ORIGINAL))["run"]
    exercise.__globals__["TemporaryDirectory"]=native_capture
    exercise(target/"measurements")
    after=check()
    write(target/"finish.json",after)
    scope={k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
    permit=write(target/"execution-permit.json",dict(**scope,start=before,finish=after,authority=ref(HERE/(ENTRY+"-authorization.json"))))
    rows=read(target/"measurements/checks.json")
    assert len(rows)==20 and all(r["passed"] and r["actual"]==r["expected"] for r in rows)
    print(write(target/(TRIAL+".json"),dict(node=TRIAL,producer=REVIEWER,environment="ISOLATED_REFERENCE",candidate=grant["candidate"],
         dataset_manifest=ref(ROOT/"ops/deploy/profiles.json"),data_origin="SYNTHETIC",operations=grant["operation"],
         execution_permit=permit,raw=ref(target/"native-snapshots.json"),observations=ref(target/"measurements/checks.json"),
         technical_scope="Four separate reference controller stores in one test process on the same machine. Independent regional fault domains were outside the registered scope.")))


if __name__=="__main__":
    run()
