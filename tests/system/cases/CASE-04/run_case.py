"""Observe the sealed resource-decision SIM through the HTTP entry and native CAP-04 gate."""
from contextlib import closing, ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from wsgiref.simple_server import make_server

CASE = Path(__file__).resolve().parent
ROOT = CASE.parents[3]
sys.path[:0] = [str(ROOT / "tests/system"), str(ROOT / "tests/api"), str(ROOT / "src")]
from permit_guard import start, finish
from r3_authority import Quiet, LocalOperations, gateway, open_authority
from eaief.gates.profiles import ProfileGate, encoded, sha
from eaief.planning import KINDS

NODE = "W12-T08"
ORACLE = CASE / "oracle"
INPUTS = ROOT / ".runtime/verified"


def save(path, doc):
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


def entry(work, inputs):
    contracts = INPUTS / "F11/contracts"
    scope = dict(domains=["operations"], environment="SIM", purpose="resource-comparison",
                 resource_ids=["CASE-04"], data_classes=["internal"], constraints=["read-only"])
    token = secrets.token_urlsafe(32)
    account = dict(role="requester", tenant="site_east", principal="analyst",
                   read_operation=True, create_scopes=[scope])
    grants = work / "sessions.json"
    save(grants, dict(environment="SIM", sessions={token:account}))
    temp = Path(os.environ["TEMP"])
    image = temp / "eaief_e2_cpython_supply/python-3.14.10-embed-amd64.zip"
    database = work / "operations.sqlite"
    results = {}
    with ExitStack() as stack:
        _, exchange = stack.enter_context(open_authority(image, temp / "e3q11a/service", contracts, grants, database))
        server = stack.enter_context(make_server("127.0.0.1", 0, gateway(exchange), handler_class=Quiet))
        worker = Thread(target=server.serve_forever)
        worker.start()
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        client = LocalOperations(contracts, server.server_port, tenant="site_east", token=token)
        for branch, data in inputs.items():
            prompt = "CAP-04 Proposal for resource adjustments, with two options, constraints and risks, author ’ s work decision.\n" + encoded(data)
            cmd = dict(environment="SIM", original_prompt=prompt, session_ref="CASE-04/" + branch, scope=scope)
            if branch == "unapproved":
                cmd["scope"] = dict(scope, constraints=["apply-allocation"])
            status, response = client.create_task(cmd, "case04-" + branch)
            row = dict(command=cmd, status=status, response=response)
            if status == 202:
                row["read_status"], row["readback"] = client.get_operation(response["operation_id"])
                row["replay_status"], again = client.create_task(cmd, "case04-" + branch)
                row["replay_same_operation"] = again == response
            results[branch] = row
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        trace = db.execute("SELECT o.id,o.tenant,o.principal,o.idem,o.fingerprint,b.command FROM operation o "
                           "JOIN outbox b ON b.id=o.id ORDER BY o.idem").fetchall()
    return dict(branches=results, outbox=trace)


def gates(work, operation, source_pin):
    auth, db_path = work / "gate-authority.sqlite", work / "reports.sqlite"
    token = secrets.token_urlsafe(24)
    port = ProfileGate(INPUTS, auth, db_path, token=token, clock=lambda:100)
    with closing(sqlite3.connect(auth)) as db, db:
        db.executescript((ROOT / "src/eaief/gates/profiles/authority.sql").read_text("utf8"))
        for stage in ("G0","G2","G4","G6"):
            b = port.engine.Binding(tenant="site_east", subject="analyst", task=operation, stage=stage,
                                    scope="CASE-04/read-only", purpose="resource-comparison", snapshot=source_pin)
            # Input and an oracle do not issue business attestations or give an analyst an execution grant.
            spec = dict(binding=asdict(b), caps=["CAP-04"], evidence={}, policy="permit", facts={},
                        vector=dict.fromkeys(port.engine.DIMENSIONS, 3))
            db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?)", (b.tenant,b.subject,b.task,stage,encoded(spec)))
            db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)", (sha(token),b.tenant,b.subject,b.task,stage))
    reports = {stage:port.evaluate(operation, stage) for stage in ("G0","G2","G4","G6")}
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True)) as db:
        receipts = dict(db.execute("SELECT receipt,source_pin FROM reports"))
    return dict(reports=reports, durable_receipts=receipts,
                origin="Independent component probe. The test supplied the Operation ID to the gate. "
                       "The R3 response supplied no product TaskSpec.")


def run(out):
    entered = start(NODE)
    seal = json.loads((ORACLE/"preregistration.json").read_bytes())
    assert pin(ORACLE/"preregistration.json") == "3e204e2447fba3cbc35dc1eab11dbf5a58155a614c551c73252984278d7dc7bc"
    assert all(pin(ORACLE/name) == value for name,value in seal["pins"].items())
    sources = json.loads((ORACLE/"source.json").read_bytes())
    small = dict(sources, budget=sources["short_budget"])
    missing = {k:v for k,v in sources.items() if k not in {"budget","short_budget"}}
    variants = dict(positive=sources, short_budget=small, missing_budget=missing,
                    counterevidence=dict(sources,baseline=sources["counterevidence"]), unapproved=sources)
    with TemporaryDirectory(prefix="eaief-case04-") as directory:
        work = Path(directory).resolve()
        observation = entry(work, variants)
        positive = observation["branches"]["positive"]
        assert positive["status"] == 202 and positive["read_status"] == 200, positive
        gate = gates(work, positive["response"]["operation_id"], seal["pins"]["source.json"])
    observed = observation["branches"]
    assert all(row["readback"] == row["response"] and row["replay_same_operation"]
               for key,row in observed.items() if key != "unapproved")
    assert observed["unapproved"]["status"] == 403 and len(observation["outbox"]) == 4
    assert all(row["decision"] == "Blocked" and row["receipt_id"] in gate["durable_receipts"]
               for row in gate["reports"].values())
    assert positive["readback"]["task_id"] is None and positive["readback"]["result_ref"] is None
    card = next(c for c in json.loads((INPUTS/"plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"]==NODE)
    rows = []
    for step in card["case_spec"]["steps"]:
        rid = step["run_id"]
        state, detail = "NOT_OBSERVED", "No routed CAP-04 task or downstream product trace in this execution."
        if rid in {"RUN-01","RUN-02"}:
            state,detail = "OBSERVED","Authenticated R3 input, operation, payload fingerprint, scoped native outbox and retry."
        elif rid == "RUN-03":
            state,detail = "MISSING","R3 reopened the operation as queued with null task_id and null result_ref."
        elif rid in {"RUN-04","RUN-05","RUN-11","RUN-17"}:
            state,detail = "COMPONENT_ONLY","Native CAP-04 obligations/gaps and blocked receipts on independently supplied TaskSpec."
        rows.append(dict(step=rid, expected=step["expected_artifact_or_state"], status=state, detail=detail))
    ended = finish(NODE,entered)
    out.mkdir(parents=True, exist_ok=False)
    for name,doc in [("entry",observation),("gate",gate),("trace",rows)]:
        save(out/(name+".json"),doc)
    manifest = dict(node_id=NODE, producer_id="Codex /root", status="INCONCLUSIVE",
                    started=entered, ended=ended, oracle=seal, command="service/python.exe -I -B -X utf8 tests/system/cases/CASE-04/run_case.py <fresh-directory>",
                    code={str(p.relative_to(ROOT).as_posix()):pin(p) for p in
                          [Path(__file__),ROOT/"tests/system/permit_guard.py",ROOT/"src/eaief/api/r3.py",ROOT/"src/eaief/api/r3_worker.py",
                           ROOT/"src/eaief/gates/profiles/__init__.py", ROOT/"src/eaief/planning/__init__.py"]},
                    planner_types=sorted(KINDS), raw={p.name:pin(p) for p in out.iterdir()},
                    reason="Four authenticated requests reopened as queued. The exact command and product readbacks supply no CAP-04 task, resource-option calculation or final recommendation. The ordinary out-of-grant allocation request was denied. Native gate receipts are supplemental.",
                    dependencies_to_resolve=["Bind a runnable CAP-04 task dispatcher, decision calculation and artifact readback to the agreed contract.",
                                             "Independently review a revised build and bind its digest to the test permit before re-execution."],
                    effects={"denied_branch_outbox_rows":0,"business_effects_total":None},
                    qualified_positive_final=False)
    save(out/"manifest.json", manifest)
    print(NODE, manifest["status"], pin(out/"manifest.json"))


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
