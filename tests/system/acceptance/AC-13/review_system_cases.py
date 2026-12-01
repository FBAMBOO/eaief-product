"""Witness each AC-13 system case in a fresh native environment under its parent's existing test permit."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0,str(ROOT/"tests/system"))
from permit_guard import finish, independent_ac13_review


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, document):
    path.write_bytes((json.dumps(document, ensure_ascii=False, indent=2)+"\n").encode())


def read(path):
    return json.loads(path.read_bytes())


def native(f, q):
    """Use a separately connected, read-only source identity, retaining the actual business and audit rows."""
    with f["witness"]() as db:
        role, mode, pid = db.execute("SELECT current_user,current_setting('transaction_read_only'),pg_backend_pid()").fetchone()
        if (role,mode)!=("m11_observe","on"):
            raise ValueError("Expected the registered read-only source role")
        state=db.execute("""SELECT tenant,id,value,revision,epoch,fence,enabled,plan_sha256 FROM eaief_exec.targets
                            WHERE tenant=%s AND id=%s""",(q["tenant"],q["target"])).fetchone()
        receipts=db.execute("""SELECT tenant,intent,id,operation,actor,request_sha256,approval_sha256,before_value,after_value,revision
                               FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision""",
                            (q["tenant"],q["target"])).fetchall()
        return dict(role=role, read_only=mode, pid=pid, state=list(state), receipts=[list(r) for r in receipts])


def holdout(engine, inputs, pg, kind, directory):
    from action_cases import provision_order, rejected
    from broker_fixture import execution_fixture
    from eaief.budget import BudgetLedger
    from eaief.reconciliation import Reconciler

    events=[]
    def expect(label,got,wanted):
        events.append(dict(check=label,actual=got,expected=wanted))
        write(directory/"checks.json",events)
        if rfc8785.dumps(got)!=rfc8785.dumps(wanted):raise AssertionError(events[-1])
    with TemporaryDirectory(prefix="eaief-sys13-"+kind,ignore_cleanup_errors=True) as store, execution_fixture(inputs,pg,Path(store)) as f:
        f.update(inputs=inputs,pg=pg,workspace=Path(store),business_contracts={})
        system=str(f["admin"].execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
        key="sys13-independent-"+kind.lower()
        q,val,proof=provision_order(f,key,"intent-"+key)
        original=f["business_contracts"][q["intent"]]
        before=native(f,q)
        expect("initial native state",before["state"][:7],["site_east",key,0,7,1,1,True])
        expect("initial native source receipt count",len(before["receipts"]),0)
        expect("reopened typed action equals authoritative source digest",sha256(rfc8785.dumps(original["action"])).hexdigest(),before["state"][-1])
        for role, statement in zip(("requester","approver","executor"),(original["draft_request"],original["draft_approval"],dict(
                request=sha256(rfc8785.dumps(original["draft_request"])).hexdigest(),approval=sha256(rfc8785.dumps(original["draft_approval"])).hexdigest())),strict=True):
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(original["draft_public_keys"][role])).verify(
                bytes.fromhex(original["draft_signatures"][role]),rfc8785.dumps(statement))
            expect("independent draft signature verified "+role,True,True)
        post=kind!="P"
        crash=engine.cut(f,q,val,proof,post)
        expect("native worker abnormal exit",crash["exit_code"]!=0,True)
        effect=native(f,q)
        expect("observed distinct source connection",before["pid"]!=effect["pid"],True)
        expect("effect count immediately after process exit",len(effect["receipts"]),int(post))
        rec=Reconciler(f["client"]())
        if post:
            receipt,=effect["receipts"]
            expect("read-only source verifies exact committed effect",receipt,
                   [q["tenant"],q["intent"],q["target"],q["operation"],q["actor"],
                    sha256(rfc8785.dumps(q)).hexdigest(),sha256(rfc8785.dumps(proof["body"])).hexdigest(),0,7,8])
        if kind=="P":
            expect("crash before commit cannot prove absence",rec.reconcile(q["tenant"],q["intent"]),"unknown_effect")
            expect("ambiguous retry remains stopped",rec.dispatch(q["tenant"],q["intent"],val,proof),"unknown_effect")
        else:
            expect("unconfirmed replay stops before delivery",rec.dispatch(q["tenant"],q["intent"],val,proof),"in_flight")
        budget=BudgetLedger(Path(store)/"sys-budget.sqlite",Path(store)/"sys-budget-sink.sqlite")
        budget.initialize({"writes":1})
        prompt=budget.add("requested","isolated review "+key,{"writes":1},actor="operator")
        if kind=="P":
            import time
            expect("approval pause",budget.pause("requested",1,"confirm this exact order",int(time.time())+60),True)
            expect("cancel before approval",budget.cancel_or_expire("requested",cancel=True),"cancelled")
            expect("old answer cannot start",budget.answer("requested",2,prompt,"confirm this exact order","operator"),False)
        if kind=="N":
            fence=budget.claim("requested",1,"independent-worker",60)
            expect("bind same original effect",budget.start_effect("requested","independent-worker",fence,q["intent"]),True)
            expect("cancel after handoff stays reconciling",budget.cancel_or_expire("requested",cancel=True),"reconciling")
        if post:
            expect("new process independently reconciles",rec.reconcile(q["tenant"],q["intent"]),"verified")
        if kind=="R":
            f["admin"].execute("UPDATE eaief_exec.targets SET enabled=false WHERE tenant=%s AND id=%s",(q["tenant"],q["target"]))
            expect("source withdrawal prevents replay",rejected(lambda:rec.dispatch(q["tenant"],q["intent"],val,proof)),True)
        if kind in ("N","R"):
            new=q|dict(intent="sys13-undo-"+kind,operation="compensate",value=0,revision=8,compensates=q["intent"])
            rv=f["validated"](new)
            if kind=="R":
                expect("no compensation when source withdrawn",rejected(lambda:rec.compensate(q["tenant"],q["intent"],new,rv,None)),True)
            else:
                foreign=f["approve"](new,rv,tenant="site_west")
                expect("foreign approval cannot apply a compensating effect",rec.compensate(q["tenant"],q["intent"],new,rv,foreign),"compensation_failed")
        last=native(f,q)
        expect("no repeated source effect",last["receipts"],effect["receipts"])
        expect("original quantity and revision",last["state"][2:4],[7,8] if post else [0,7])
        with closing(sqlite3.connect(f["client"]().path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            rows=db.execute("SELECT intent,phase FROM phases ORDER BY rowid").fetchall()
        expect("source intent appears in durable journal",any(row[0]==q["intent"] for row in rows),True)
        measured = dict(postgres_system_id=system,contract=original,before=before,crash=crash,
                        at_exit=effect,after=last,phases=rows,workflow=budget.inspect())
        write(directory/"witness.json",measured)
        return system


def run(inputs, pg, evidence):
    if evidence != ROOT/"evidence" or inputs != ROOT/".runtime/verified":
        raise ValueError("Use the admitted inputs and this project's evidence directory")
    with independent_ac13_review() as binding:
        # Only after the upstream accepted subject and all three READY nodes are verified.
        module=importlib.util.spec_from_file_location("reviewed_original_ac13",HERE/"run.py")
        engine=importlib.util.module_from_spec(module)
        module.loader.exec_module(engine)
        attempt=1
        while (evidence/"W12-A13"/f"system-platform-{attempt:03}").exists():attempt+=1
        raw=evidence/"W12-A13"/f"system-platform-{attempt:03}"/"replay"
        engine.run(inputs,pg,raw)
        replay=read(raw/"manifest.json")
        cases=read(raw/"cases.json")
        isolation=read(raw/"isolation.json")
        regression=read(raw/"checks.json")
        contract=read(inputs/"plan/dispatch/dag.json")
        ids={k["id"]:k for k in contract["nodes"]}
        clusters={i["source_system_id"] for i in isolation.values()}
        if len(clusters)!=3 or not all(digest(raw/n)==p for n,p in replay["raw"].items()):
            raise ValueError("Inconsistent independent replay")
        dirs=[]
        for kind in ("P","N","R"):
            case="T-AC13-"+kind
            node="SYS-"+case
            directory=evidence/node/f"independent-platform-{attempt:03}"
            directory.mkdir(parents=True,exist_ok=False)
            dirs.append((kind,node,directory))
            write(directory/"oracle.json",ids[node]["detail"])
            write(directory/"original-replay.json",dict(case=case,actual=cases[case],isolation=isolation[case],
                checks=[r for r in regression if r["case"]==case],source_manifest=digest(raw/"manifest.json"),
                attribution="Fresh execution by the independent witness using the accepted producer's runner."))
            finish("W12-A13",binding)
            cluster=holdout(engine,inputs,pg,kind,directory)
            if cluster in clusters:raise ValueError("Reused a database cluster across system witnesses")
            clusters.add(cluster)
        end=finish("W12-A13",binding)
        for kind,node,directory in dirs:
            write(directory/"guards.json",dict(start=binding,finish=end))
            write(directory/"manifest.json",dict(node_id=node,producer_id="Codex /root/platform",collected_at=datetime.now(timezone.utc).isoformat(),
                parent_subject_sha256=binding["independent_review"]["accepted_subject"]["sha256"],permit_sha256=binding["target_sha256"],
                oracle_sha256=digest(directory/"oracle.json"),component_sha256=digest(Path(__file__)),raw={
                    p.name:digest(p) for p in sorted(directory.iterdir()) if p.is_file()},
                disposition="Bounded local observation submitted for separate technical review"))
            print(node,digest(directory/"manifest.json"))


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
