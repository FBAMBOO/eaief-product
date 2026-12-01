"""Verify the separate development candidate through a disposable instance of the EAIEF workspace."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(HERE)]
from adapters.agent.reference import ReferenceHost, credential_hash
from adapters.agent.reference.http import serve
from eaief.budget import BudgetLedger
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView
from candidate import ResourceDecisionView


def run(out):
    seal = ROOT/"tests/system/cases/CASE-04/oracle"
    data = json.loads((seal/"source.json").read_bytes())
    gold = json.loads((seal/"expected.json").read_bytes())
    log = {}
    with TemporaryDirectory() as folder:
        work = Path(folder)
        ledger = BudgetLedger(work/"tasks.sqlite", work/"nominal-source.sqlite")
        ledger.initialize({"proposal_nodes":4})
        tasks = TaskView(ledger, "site_east")
        origin = work/"source.sqlite"
        sessions = work/"sessions.sqlite"
        token, other = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        with closing(sqlite3.connect(sessions)) as db, db:
            db.executescript((ROOT/"adapters/agent/reference/authority.sql").read_text("utf8"))
            db.executemany("INSERT INTO host_sessions VALUES(?,?,?,'requester',1,?,1,?)",
                           [(credential_hash(t),"site_east",name,int(time())+120,b'{"views":["U01","U05"]}')
                            for t,name in [(token,"analyst"),(other,"observer")]])
        host = ReferenceHost(sessions,None,None,None,None,None,None)
        view = ResourceDecisionView(tasks, origin)
        with closing(sqlite3.connect(origin, isolation_level=None)) as source, serve(host,workspace=Workspace({"U01":tasks,"U05":view})) as access:
            source.execute("CREATE TABLE current_sources(tenant TEXT,actor TEXT,task TEXT,enabled INTEGER,body BLOB,"
                           "PRIMARY KEY(tenant,actor,task))")
            def call(who, uid, cmd):
                status, raw, _ = http(access["port"], who, "/api/views/"+uid, cmd)
                return status, json.loads(raw)
            for key,doc in [("base",data),("low",dict(data,budget=17)),("missing",{k:v for k,v in data.items() if k!="budget"})]:
                raw = json.dumps(doc,ensure_ascii=False).encode()
                source.execute("INSERT INTO current_sources VALUES('site_east','analyst',?,1,?)",(key,raw))
                params = dict(prompt="Recommendations for resource adjustments to be made and made for decision",scope="CAP-04/sha256:"+sha256(raw).hexdigest())
                status, created = call(token,"U01",dict(operation="create_task",record_id=key,revision=0,parameters=params))
                assert status == 200, created
                cmd = dict(operation="impact",record_id=key,revision=created["result"]["revision"],parameters={})
                status, result = call(token,"U05",cmd)
                assert status == 200, result
                summary = result["result"]["summary"]
                assert summary["initial_unmet"]==gold["initial_unmet"] and summary["counterevidence_unmet"]==gold["counterevidence_unmet"]
                assert summary["causal_claim"]==gold["causal_claim"] and summary["state"]=="pending_human_decision"
                for name,item in summary["options"].items():
                    expected = dict(gold["options"][name])
                    if key != "base":
                        expected["feasible"] = None if key=="missing" else gold["short_budget"][name]
                    assert item == expected
                assert sorted(summary["options"])==sorted(gold["options"]) and summary["gaps"]==(["budget"] if key=="missing" else [])
                log[key] = summary
                assert call(other,"U05",cmd)[0] in (403,409)
                assert call(token,"U05",dict(cmd,operation="apply_allocation"))[0] == 400
            source.execute("UPDATE current_sources SET enabled=0 WHERE task='missing'")
            assert call(token,"U05",cmd)[0] == 403
            source.execute("UPDATE current_sources SET enabled=1,body=? WHERE task='missing'",(b'{}',))
            assert call(token,"U05",cmd)[0] == 409
            log["controls"] = ["other requester unavailable", "write operation unregistered", "withdrawn source denied",
                               "changed source requires new pin"]
    out.mkdir(parents=True,exist_ok=False)
    (out/"observations.json").write_text(json.dumps(log,indent=2,ensure_ascii=False)+"\n","utf8")
    pin = lambda path:sha256(path.read_bytes()).hexdigest()
    report = dict(subject_sha256=pin(HERE/"candidate.py"), protocol_sha256=pin(Path(__file__)),
                  observations_sha256=pin(out/"observations.json"), oracle_sha256=pin(seal/"preregistration.json"),
                  scope="Local development experiment using an alternative registered U05 reader. Not installed in the active project build.",
                  formal_test_result=None)
    (out/"manifest.json").write_text(json.dumps(report,indent=2)+"\n","utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
