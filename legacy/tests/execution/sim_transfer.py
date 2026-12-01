"""Exercise the real work-order adapter on independent isolated databases and source connections."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import json
import runpy
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
provision=runpy.run_path(str(ROOT/"integrations/20261130/work-orders/transfer.py"))["provision"]

def run(out):
    out.mkdir(exist_ok=False,parents=True)
    observations={}
    for scenario in ("current","revision","policy","revoked","expired","capacity"):
        with TemporaryDirectory(prefix="eaief-team-source-") as home:
            database=Path(home)/"source.sqlite"
            plugin,tokens,q=provision(database)
            def source():
                with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
                    conn.execute("BEGIN")
                    return dict(order=conn.execute("SELECT id,team,revision FROM work_orders").fetchone(),
                                receipts=conn.execute("SELECT intent,body_pin,old_team,new_team,before_revision,after_revision,approver,executor FROM effects").fetchall())
            before=source()
            proposed=plugin.prepare(tokens["requester"],q)
            pre=plugin.outcome(tokens["observer"],q)
            assert pre["state"]=="unverified" and before==source()
            try:plugin.submit(tokens["executor"],q)
            except PermissionError:pass
            else:raise AssertionError("An unsigned source operation ran")
            assert before==source()
            expiry=time()+100
            approved=plugin.approve(tokens["approver"],q,expiry)
            assert proposed==approved and before==source()
            if scenario=="current":
                with ThreadPoolExecutor(4) as pool:
                    accepts=list(pool.map(lambda _:plugin.submit(tokens["executor"],q),range(8)))
                assert all(a==dict(state="accepted",receipt=approved) for a in accepts)
                after=source()
                proof=plugin.outcome(tokens["observer"],q)
                assert after["order"]==("W-100","A",8) and len(after["receipts"])==1
                assert after["receipts"][0]==(q["intent"],approved,"B","A",7,8,"sim-approver","sim-executor")
                assert proof["state"]=="verified" and proof["receipt"]==approved and proof["after_team"]=="A"
                # A subsequent, independent approved transfer changes current state without erasing the first receipt.
                next_req=dict(q,intent=q["intent"]+"-return",to_team="B",expected_revision=8)
                plugin.prepare(tokens["requester"],next_req)
                plugin.approve(tokens["approver"],next_req,expiry)
                plugin.submit(tokens["executor"],next_req)
                historical=plugin.outcome(tokens["observer"],q)
                second=plugin.outcome(tokens["observer"],next_req)
                assert historical["state"]=="historical_effect" and second["state"]=="verified" and source()["order"]==("W-100","B",9)
                observations[scenario]=dict(before=before,before_read=pre,after=after,distinct_receipts=len(set(a["receipt"] for a in accepts)),
                                           retry_count=len(accepts),verified=proof,historical=historical,second=second,final_source=source())
            else:
                changes={"revision":"UPDATE work_orders SET revision=revision+1","policy":"UPDATE policy SET epoch=epoch+1",
                         "revoked":"UPDATE principals SET enabled=0 WHERE role='approver'","expired":"UPDATE approvals SET expires=0",
                         "capacity":"UPDATE teams SET capacity=0 WHERE id='A'"}
                with closing(sqlite3.connect(database)) as native,native:native.execute(changes[scenario])
                before_attempt=source()
                try:plugin.submit(tokens["executor"],q)
                except (ValueError,PermissionError) as error:reason=str(error)
                else:raise AssertionError(scenario)
                assert source()==before_attempt and not source()["receipts"]
                result=plugin.outcome(tokens["observer"],q)
                assert result["state"]=="unverified"
                observations[scenario]=dict(initial=before,at_submission=before_attempt,source_after=source(),reason=reason,readback=result)
    manifest=dict(environment="isolated SIM",timestamp=datetime.now(timezone.utc).isoformat(),inputs={},
        observations=observations,scope="Exact authorized team transfer with four distinct fixture roles, native rows and read-only readback.")
    for path in [Path(__file__),ROOT/"adapters/work_orders/__init__.py",ROOT/"integrations/20261130/work-orders/transfer.py"]:
        manifest["inputs"][path.relative_to(ROOT).as_posix()]=sha256(path.read_bytes()).hexdigest()
    (out/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("6 source environments verified")

if __name__=="__main__":run(Path(sys.argv[1]))
