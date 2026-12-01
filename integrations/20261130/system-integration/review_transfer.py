"""Reopen independent native rows around a freshly authorized ordinary team transfer and its repeat."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

import rfc8785

ROOT=Path(__file__).resolve().parents[3]
LAUNCH=ROOT/"integrations/20261130/work-orders/transfer.py"


def run(out):
    entry=runpy.run_path(str(LAUNCH))
    from adapters.work_orders import WorkOrders
    with TemporaryDirectory(prefix="eaief-transfer-review-") as tmp:
        db=Path(tmp)/"source.sqlite"
        plugin,roles,q=entry["provision"](db,order="ROB-27",origin="triage",target="delivery")
        def snapshot():
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as rd:
                rd.execute("BEGIN")
                return {k:rd.execute(query).fetchall() for k,query in {
                    "order":"SELECT id,team,revision FROM work_orders", "effects":"SELECT intent,body_pin,old_team,new_team,before_revision,after_revision FROM effects",
                    "proposals":"SELECT intent,body_pin,requester FROM proposals", "approvals":"SELECT intent,body_pin,approver FROM approvals"}.items()}
        before=snapshot()
        pin=sha256(rfc8785.dumps({"operation":"transfer_work_order","environment":"SIM","request":q})).hexdigest()
        assert not before["effects"] and plugin.outcome(roles["observer"],q)["state"]=="unverified"
        assert plugin.prepare(roles["requester"],q)==pin
        assert plugin.approve(roles["approver"],q,time()+90)==pin
        authorized=snapshot()
        assert authorized["proposals"]==[(q["intent"],pin,"sim-requester")] and authorized["approvals"]==[(q["intent"],pin,"sim-approver")]
        assert before["order"]==authorized["order"]==[("ROB-27","triage",7)] and not authorized["effects"]
        result=plugin.submit(roles["executor"],q)
        assert WorkOrders(db).submit(roles["executor"],q)==result=={"state":"accepted","receipt":pin}
        after=snapshot()
        assert after["order"]==[("ROB-27","delivery",8)] and after["effects"]==[(q["intent"],pin,"triage","delivery",7,8)]
        assert WorkOrders(db).readback(roles["observer"],q)["state"]=="verified"
    cli=json.loads(subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(LAUNCH),"--order","SIM-CLI-71","--from-team","today","--to-team","tomorrow"]))
    assert cli["before"]["state"]=="unverified" and cli["accepted"]==cli["repeat"] and cli["source"]["after_team"]=="tomorrow"
    out.mkdir(parents=True,exist_ok=False)
    report=dict(scope="isolated ordinary transfer through fresh CLI and independent native persistence",producer="independent integration review",
                components={p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest() for p in
                            (ROOT/"adapters/work_orders/__init__.py",LAUNCH,ROOT/"tests/execution/sim_transfer.py",Path(__file__))},
                before=before,approved=authorized,after=after,readback="verified",cli=cli)
    (out/"review.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print("CLI, request binding, independent source and idempotent restart passed")


if __name__=="__main__":run(Path(sys.argv[1]))
