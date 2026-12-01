"""Isolated corrective test. Use normal broker submissions with fresh, individually signed requests."""
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import psycopg

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(p) for p in (Path(__file__).parent,ROOT/"src",ROOT/"tests/execution")]
from source import SCHEMA, BoundConditionalSource, adopt
from broker_fixture import execution_fixture
from eaief.execution import Broker,pin


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    observations=[]
    def check(name,actual,expected):
        observations.append(dict(test=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(observations[-1])
    def write(name,doc):
        (out/name).write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n","utf8")
    origin=ROOT/"evidence/W12-T09/attempt-003/trace.json"
    template=next(r["observed"]["execution_action"] for r in json.loads(origin.read_bytes()) if r["step"]=="RUN-14")
    with TemporaryDirectory(ignore_cleanup_errors=True) as work,execution_fixture(inputs,pg,Path(work)) as f:
        f["admin"].execute(SCHEMA)
        tenant="site_east"
        base=f["client"]().source
        port=BoundConditionalSource(base.connect,base.observe,f["tokens"][tenant,"operator"])
        broker=Broker(Path(work)/"corrected.sqlite",port,f["val"]["validator"].reopen)
        order="W-corrective"
        f["register"](order,value=3)
        f["admin"].execute("UPDATE eaief_exec.targets SET revision=7 WHERE tenant=%s AND id=%s",(tenant,order))
        contract=deepcopy(template)
        contract["target_ref"].update(id=order,revision=7)
        contract["expected_effect"].update(target=order,actor="operator",epoch=1,fence=1)
        contract["scope"].update(purpose="bounded-test",resource_ids=[order])
        contract["idempotency_key"]="one-authorized-change"
        validations={}
        def validate(q):
            key=pin(q)
            if key not in validations:
                validations[key]=f["validated"](q)
            return validations[key]
        def submit(q):
            ref=validate(q);proof=f["approve"](q,ref)
            return broker.submit(q,ref,proof)
        def witness():
            with f["witness"]() as db:
                state=db.execute("SELECT value,revision,plan_sha256 FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(tenant,order)).fetchone()
                effects=db.execute("SELECT intent,operation,before_value,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision",(tenant,order)).fetchall()
            return dict(value=state[0],version=state[1],admitted=state[2],effects=[list(r) for r in effects])
        q=f["request"](order,contract["idempotency_key"],value=7,revision=7,plan_sha256=pin(contract))
        check("unregistered body",submit(q|dict(intent="unregistered")),"denied")
        enrolled=adopt(f["admin"],f["val"]["registry"],tenant,order,contract)
        check("source re-derives the registered canonical digest",enrolled,pin(contract))
        with f["witness"]() as db:
            doc,authority=db.execute("SELECT canonical_body,registered_by FROM eaief_exec.adopted_intents").fetchone()
            check("read-only native body is the exact named plan",json.loads(bytes(doc)),contract)
            check("source account that adopted the plan",authority,"sim_admin")
        before=witness()
        changed=q|dict(intent="separately-approved-key")
        check("independently authorized request uses different business idempotency key",submit(changed),"denied")
        check("no receipt and no version change for separately approved wrong key",witness(),before)
        check("different native operation",submit(q|dict(intent="other-operation",operation="compensate",compensates="original")),"denied")
        check("changed request amount",submit(q|dict(intent="other-amount",value=5)),"denied")
        check("all rejected operation variants preserve the order",witness(),before)
        # Exercise a same-key mismatch at the source port, avoiding Broker's earlier immutable intent check.
        for label,delta in (("amount",dict(value=9)),("revision",dict(revision=6)),("epoch",dict(epoch=2)),("fence",dict(fence=2)),
                            ("operation",dict(operation="compensate",compensates="unrelated"))):
            wrong=q|delta
            ref=validate(wrong)
            check("same declared key, wrong "+label,port.submit(wrong,f["approve"](wrong,ref)),"denied")
        check("legal request receives ordinary transport acceptance",submit(q),"accepted")
        check("explicit independent business readback",broker.readback(tenant,q["intent"])["state"],"verified")
        after=witness()
        check("one authorized original conditional effect",after["effects"],[[q["intent"],"set_quantity",3,7,8]])
        check("value and revision",[after["value"],after["version"]],[7,8])
        check("repeat native approved key",port.submit(q,f["approve"](q,validate(q))),"previous")
        check("no second effect",witness(),after)
        # A separate native plan is required for compensation.
        undo=deepcopy(contract)
        undo["idempotency_key"]="signed-compensation"
        undo["target_ref"]["revision"]=8
        undo.update(expected_target_version="8",parameters={"quantity":3})
        undo["capability_ref"]["id"]="SIM/compensate"
        undo["expected_effect"].update(operation="compensate",before_revision=8,after_revision=9,after_value=3,compensates=q["intent"])
        upin=adopt(f["admin"],f["val"]["registry"],tenant,order,undo)
        comp=f["request"](order,undo["idempotency_key"],operation="compensate",value=3,revision=8,compensates=q["intent"],plan_sha256=upin)
        check("old source plan no longer authorizes a source commit",port.submit(q,{}),"denied")
        check("new independently scoped compensation",submit(comp),"accepted")
        check("compensation independently verified",broker.readback(tenant,comp["intent"])["state"],"verified")
        final=witness()
        check("both receipts and restored business quantity",[final["value"],final["version"],len(final["effects"])],[3,9,2])
        try:
            with f["admin"].transaction():
                f["admin"].execute("DELETE FROM eaief_exec.adopted_intents WHERE digest=%s",(enrolled,))
        except psycopg.Error as exc:
            check("even authenticated admin delete cannot overwrite adopted history",exc.sqlstate,"P0001")
        else:raise AssertionError("prior plan was removed")
        write("native-readback.json",dict(before=before,after=after,final=final,adopted=[contract,undo]))
    write("checks.json",observations)
    digest=lambda p:sha256(p.read_bytes()).hexdigest()
    files=[Path(__file__).resolve(),Path(__file__).with_name("source.py").resolve(),origin,ROOT/"src/eaief/execution/__init__.py",
           ROOT/"src/eaief/execution/source.sql",ROOT/"tests/execution/broker_fixture.py"]
    write("manifest.json",dict(node_id="W09-action-intent-correction",producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
          scope="Standalone isolated SIM corrective experiment on a new local postgresql cluster; no deployed product or accepted subject changed.",
          assertions=len(observations),components={p.relative_to(ROOT).as_posix():digest(p) for p in files},
          raw={p.name:digest(p) for p in out.glob("*.json")}))
    print(len(observations),digest(out/"manifest.json"))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
