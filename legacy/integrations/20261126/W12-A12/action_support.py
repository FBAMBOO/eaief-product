"""Shared evidence support for the two signed business-action acceptance cards."""
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT / name) for name in ("src","tests/system","tests/system/cases/CASE-05","tests/execution")]
from permit_guard import finish
from run_case import source_evidence, rejected
from broker_fixture import execution_fixture
from capability_fixture import planning_fixture, encoded, pin
from eaief.approval import provision
from eaief.execution import adopt, install_contract_schema, ConditionalSource


def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n","utf8")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


class Observations:
    def __init__(self,node,out,binding):
        self.permit=binding
        self.node,self.out=node,out
        out.mkdir(parents=True,exist_ok=False)
        self.cases={}
        self.checks=[]
        self.isolation={}

    @contextmanager
    def fixture(self,inputs,pg,case):
        with TemporaryDirectory(ignore_cleanup_errors=True) as work, execution_fixture(inputs,pg,Path(work)) as f:
            with f["witness"]() as observer:
                source_rows=observer.execute("SELECT count(*) FROM eaief_exec.targets").fetchone()[0]
            if type(f["client"]().source) is not ConditionalSource:
                raise RuntimeError("The W09 integration is not the fixture's native execution port")
            migration=install_contract_schema(f["admin"])
            system_id=f["admin"].execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
            self.check(case,"new order source starts empty",source_rows,0)
            self.check(case,"independent PostgreSQL cluster for each original case",
                       str(system_id) not in {row["source_system_id"] for row in self.isolation.values()},True)
            f.update(inputs=inputs,pg=pg,workspace=Path(work),business_contracts={})
            self.isolation[case]=dict(source_system_id=str(system_id),initial_orders=source_rows,contract_migration=migration,
                                      business_contracts=f["business_contracts"])
            yield f

    def check(self,case,name,got,want):
        row=dict(case=case,test=name,actual=got,expected=want,passed=got==want)
        self.checks.append(row)
        if not row["passed"]:
            save(self.out/"failed-checks.json",self.checks)
            raise AssertionError(row)

    def record(self,case,raw):
        self.cases[case]=raw

    def seal(self,runner):
        end=finish(self.node,self.permit)
        ids={"T-AC"+self.node[-2:]+"-"+kind for kind in ("P","N","R")}
        if ids!=set(self.cases) or ids!={r["case"] for r in self.checks}:
            raise ValueError("The registered original three cases must each have source observations and assertions")
        for name,doc in (("cases",self.cases),("isolation",self.isolation),("checks",self.checks),("permit",dict(start=self.permit,finish=end))):
            save(self.out/(name+".json"),doc)
        components=[Path(__file__).resolve(),runner.resolve(),ROOT/"tests/system/cases/CASE-05/run_case.py",ROOT/"tests/execution/broker_fixture.py"]
        save(self.out/"manifest.json",dict(node_id=self.node,producer_id="Codex /root/core",observed_at=datetime.now(timezone.utc).isoformat(),
             original_cases=sorted(ids),assertions=len(self.checks),components={p.relative_to(ROOT).as_posix():sha(p) for p in components},
             scope="Only isolated synthetic order operations during the separately granted F4 window.",
             raw={p.name:sha(p) for p in self.out.glob("*.json")}))
        print(self.node,len(self.checks),sha(self.out/"manifest.json"))


def provision_order(f,order,intent):
    f["register"](order)
    target=dict(tenant="site_east",kind="source",id=order,revision=7)
    with planning_fixture(f["inputs"],f["pg"],f["workspace"]/("action-"+order),task="approval-"+order,
                          profile_change=dict(target_ref=target,target_version="7")) as plan_env:
        draft=plan_env["planner"].propose(plan_env["context_ref"],"action",{"quantity":7})
        keys=plan_env["approval_keys"]
        provision(plan_env["approval_source"],"site_east",order,1,7,{k:v.public_key().public_bytes_raw() for k,v in keys.items()})
        request=dict(operation=draft["digest"],tenant="site_east",subject="requester",target=order,
                     environment="isolated-sim",revision=7,epoch=1,purpose="bounded-test",effect="append-marker",params={"quantity":7})
        now=int(time())
        grant=dict(request=pin(request),expires=now+300,**{"from":now-5},signer="approver",subject="requester",delegate="executor",max_quantity=7)
        statements=(request,grant,dict(request=pin(request),approval=pin(grant)))
        signatures={r:keys[r].sign(encoded(v)) for r,v in zip(("requester","approver","executor"),statements)}
        if not plan_env["planner"].approval_matches(draft["reference"],request,grant,signatures):
            raise ValueError("M10 did not confirm the M07 planning draft")
    action=deepcopy(draft["plan"])
    action.update(capability_ref=dict(tenant="site_east",kind="capability",id="SIM/set_quantity",revision=1),
                  expected_effect=dict(operation="set_quantity",target=order,before_revision=7,after_revision=8,after_value=7,
                                       actor="operator",epoch=1,fence=1,draft_sha256=draft["digest"],draft_approval_sha256=pin(grant)),
                  idempotency_key=intent,recovery_mode="reconcile")
    action["scope"].update(purpose="bounded-test",resource_ids=[order])
    f["val"]["registry"]._check("ActionIntent",action)
    f["admin"].execute("UPDATE eaief_exec.targets SET revision=7 WHERE id=%s AND tenant='site_east'",(order,))
    if adopt(f["admin"],f["val"]["registry"],"site_east",order,action)!=pin(action):
        raise ValueError("The source owner did not register the specific order")
    with f["witness"]() as observer:
        pin_from_source=observer.execute("SELECT plan_sha256 FROM eaief_exec.targets WHERE tenant='site_east' AND id=%s",(order,)).fetchone()[0]
        persisted=observer.execute("SELECT canonical_body FROM eaief_exec.adopted_intents WHERE tenant='site_east' AND target_id=%s AND digest=%s",
                                   (order,pin_from_source)).fetchone()
    if pin_from_source!=pin(action) or not persisted or bytes(persisted[0])!=encoded(action):
        raise ValueError("Native admitted action bytes differ")
    req=f["request"](order,intent,revision=7,value=7,plan_sha256=pin_from_source)
    ref=f["validated"](req)
    proof=f["approve"](req,ref)
    with f["witness"]() as observer:
        native_key=observer.execute("SELECT approval_key FROM eaief_exec.targets WHERE tenant=%s AND id=%s",
                                    ("site_east",order)).fetchone()[0]
    f["business_contracts"][intent]=dict(draft=draft,draft_request=request,draft_approval=grant,
        draft_signatures={k:v.hex() for k,v in signatures.items()},action=action,source_plan_sha256=pin_from_source,
        draft_public_keys={k:v.public_key().public_bytes_raw().hex() for k,v in keys.items()},native_public_key=bytes(native_key).hex(),
        request=req,validation=ref,native_approval=proof,source_action=json.loads(bytes(persisted[0])))
    return req,ref,proof


def timeout_after_commit(f, audit, case, target):
    q,ref,approval=provision_order(f,target,"timeout-"+case)
    broker=f["client"]()
    from eaief.reconciliation import Reconciler
    rec=Reconciler(broker)
    audit.check(case,"fresh durable intent before timed response",rec.prepare(q),"prepared")
    submit=broker.source.submit
    def late_response(request,proof):
        state=submit(request,proof)
        audit.check(case,"native committed before response timeout",state,"accepted")
        raise TimeoutError("SIM transport timed out after the source committed")
    broker.source.submit=late_response
    try:
        audit.check(case,"unknown following actual source mutation",broker.submit(q,ref,approval),"unknown_effect")
    finally:
        broker.source.submit=submit
    before=source_evidence(f,q)
    fresh=f["client"]()
    audit.check(case,"indeterminate duplicate does not dispatch",fresh.submit(q,ref,approval),"unknown_effect")
    audit.check(case,"new connection independently reconciles the receipt",Reconciler(fresh).reconcile(q["tenant"],q["intent"]),"verified")
    after=source_evidence(f,q)
    audit.check(case,"one committed source effect across timeout and readback",
                [before==after,len(after["receipts"]),after["state"][:2]],[True,1,[7,8]])
    return dict(request=q,before_readback=before,after_readback=after,status=fresh.status(q["tenant"],q["intent"]),
                journal=journal(fresh.path))


def journal(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        return {name:[list(row) for row in db.execute(query)] for name,query in {
            "jobs":"SELECT tenant,intent,source_pin,state,owner FROM jobs ORDER BY rowid",
            "phases":"SELECT tenant,intent,phase,at FROM phases ORDER BY rowid",
            "cases":"SELECT tenant,intent,owner,state FROM recovery_cases ORDER BY rowid",
            "recoveries":"SELECT tenant,intent,state,at FROM recovery_events ORDER BY seq"}.items()}
