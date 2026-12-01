"""Independent AC-12 business-order observations. Every selected SYS has its own fresh PG source."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from time import time

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from witness_gate import BUILD,ROOT,check_witness,recheck


def pin(obj):return sha256(rfc8785.dumps(obj)).hexdigest()


def write(path,obj):
    with path.open("x",encoding="utf8",newline="\n") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.write("\n")


def native(f,req):
    with f["witness"]() as db:
        role,mode=db.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
        target=db.execute("""SELECT value,revision,epoch,fence,plan_sha256 FROM eaief_exec.targets
                             WHERE tenant=%s AND id=%s""",(req["tenant"],req["target"])).fetchone()
        rows=db.execute("""SELECT intent,operation,request_sha256,approval_sha256,before_value,after_value,revision
                    FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision""",(req["tenant"],req["target"])).fetchall()
    return dict(role=role,read_only=mode,target=list(target),receipts=[list(r) for r in rows])


def pairs(orders,requires,predicate):
    rows=[]
    for name,order in orders.items():
        req,action,grant=order["request"],order["source_action"],order["native_approval"]
        requires(name+" persisted plan and approval",[pin(action),pin(req),pin(order["validation"])],
                 [req["plan_sha256"],grant["body"]["request_sha256"],grant["body"]["validator_sha256"]])
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(order["native_public_key"])).verify(
            bytes.fromhex(grant["signature"]),rfc8785.dumps(grant["body"]))
        for other,item in orders.items():
            got=predicate(action,item["request"])
            requires("offline registered contract "+name+" / "+other,got,other==name)
            rows.append(dict(contract=name,request=other,matches=got))
    return rows


def observe(node,out,inputs,pg,support,approved,predicate,build_module):
    begin=check_witness([node])
    out.mkdir(parents=True,exist_ok=False)
    write(out/"start.json",begin)
    case=node.removeprefix("SYS-")
    rows=[]
    raw={}
    def assert_equal(name,actual,expected):
        holds=rfc8785.dumps(actual)==rfc8785.dumps(expected)
        rows.append(dict(test=name,actual=actual,expected=expected,passed=holds))
        if not holds:
            write(out/"failure.json",rows)
            raise AssertionError(name)
    audit=support["Observations"]("W12-A12",out/"native",begin)
    with audit.fixture(inputs,pg,case) as f:
        client=f["client"]()
        assert_equal("loaded actual build-003 native source type",type(client.source) is build_module.ConditionalSource,True)
        issue=support["provision_order"]
        req,ref,proof=issue(f,"W-100","sys-exact-order")
        before=native(f,req)
        assert_equal("independent PG observer and original version",[before["role"],before["read_only"],*before["target"][:2],before["receipts"]],
                     ["m11_observe","on",0,7,[]])
        from eaief.reconciliation import Reconciler
        recon=Reconciler(client)
        if node.endswith("-P"):
            assert_equal("request without an approval rejected",support["rejected"](lambda:client.submit(req,ref,{})),True)
        if node.endswith(("-P","-N")):
            for field,value in (("environment","other-SIM"),("value",6)):
                assert_equal("ordinary unapproved order edit "+field,support["rejected"](lambda:client.submit(dict(req,**{field:value}),ref,proof)),True)
            assert_equal("no effects before independent approval",native(f,req),before)
            expired,ev,_=issue(f,"sys-expired","sys-expiry")
            past=f["approve"](expired,ev,changes={"until":int(time())-1})
            assert_equal("source rejects expired approval",client.submit(expired,ev,past),"denied")
            raw["expired"]=dict(proof=past,source=native(f,expired))
            assert_equal("expired has no source receipt",raw["expired"]["source"]["receipts"],[])
        stale,sv,sa=issue(f,"sys-state-change","sys-stale")
        initial=native(f,stale)
        field="epoch" if node.endswith("-N") else "revision"
        stmt={"epoch":"UPDATE eaief_exec.targets SET epoch=epoch+1 WHERE tenant=%s AND id=%s",
              "revision":"UPDATE eaief_exec.targets SET revision=revision+1 WHERE tenant=%s AND id=%s"}
        f["admin"].execute(stmt[field],(stale["tenant"],stale["target"]))
        assert_equal("current source "+field+" excludes prior approval",client.submit(stale,sv,sa),"denied")
        assert_equal("same stale request cannot issue effect",f["client"]().submit(stale,sv,sa),"denied")
        newest=native(f,stale)
        expected=list(initial["target"]);expected[2 if field=="epoch" else 1]+=1
        assert_equal("native state and zero stale effects",[newest["target"],newest["receipts"]],[expected,[]])
        raw["changed"]=dict(field=field,before=initial,after=newest)
        assert_equal("durable exact order",recon.prepare(req),"prepared")
        assert_equal("normal source submit",client.submit(req,ref,proof),"accepted")
        accepted=client.status(req["tenant"],req["intent"])
        assert_equal("acceptance before independent readback",accepted["state"],"accepted")
        committed=native(f,req)
        assert_equal("actual one native source effect and exact approval fingerprint",committed["receipts"],[[
                req["intent"],req["operation"],pin(req),pin(proof["body"]),0,req["value"],req["revision"]+1]])
        assert_equal("source value and independent version/epoch/fence",committed["target"],
                     [req["value"],req["revision"]+1,req["epoch"],req["fence"],req["plan_sha256"]])
        assert_equal("fresh client independently verified",Reconciler(f["client"]()).reconcile(req["tenant"],req["intent"]),"verified")
        assert_equal("repeated exact order returns original state",f["client"]().submit(req,ref,proof),"verified")
        assert_equal("exact replay produces no additional effects",native(f,req),committed)
        raw["ordinary"]=dict(before=before,accepted=accepted,committed=committed,after_replay=native(f,req))
        if node.endswith("-N"):
            ack=approved["no_effect_ack"](f,support,audit,case)
            assert_equal("actual HTTP 200 with zero source effects",[ack["http_status"],ack["readback"],native(f,ack["request"])["receipts"]],[200,"accepted",[]])
            late=support["timeout_after_commit"](f,audit,case,"sys-late-response")
            assert_equal("indeterminate response requires actual readback; one native effect",
                         [late["status"]["state"],len(native(f,late["request"])["receipts"])],["verified",1])
            raw.update(ack_only=ack,late_response=late)
        raw["offline_pairs"]=pairs(f["business_contracts"],assert_equal,predicate)
        raw["orders"]=f["business_contracts"]
        raw["journal"]=support["journal"](f["client"]().path)
        jobs=[r for r in raw["journal"]["jobs"] if r[1]==req["intent"]]
        assert_equal("journal records the same verified native request",[len(jobs),jobs[0][2],jobs[0][3]],[1,pin(req),"verified"])
        raw["cluster"]=audit.isolation[case]["source_system_id"]
        raw["migration"]=audit.isolation[case]["contract_migration"]
    controls=rows+audit.checks
    end=recheck(begin)
    write(out/"observations.json",raw);write(out/"checks.json",controls);write(out/"finish.json",end)
    write(out/"manifest.json",dict(node_id=node,producer_id="Codex /root/platform",parent=begin["parent"],
              build=begin["build"],protocol=begin["protocol"],observed_at=datetime.now(timezone.utc).isoformat(),
              status="PASS_BOUNDED",assertions=len(controls),source_system_id=raw["cluster"],original_case=case,
              operation="Independent replay of ordinary SIM orders and independent read-only PostgreSQL/SQLite observation",
              limits="Cross-contract comparisons consume only registered legitimate order bodies offline. They do not represent extra source submissions. No enterprise action.",
              scripts={x.relative_to(ROOT).as_posix():sha256(x.read_bytes()).hexdigest() for x in (Path(__file__),HERE/"witness_gate.py")},
              evidence={x.name:sha256(x.read_bytes()).hexdigest() for x in sorted(out.glob("*.json"))}))


def run(inputs,pg,suffixes,output):
    if inputs!=ROOT/".runtime/verified" or suffixes not in ("PNR","P","N","R"):raise ValueError("Use the registered SIM inputs and named case(s)")
    chosen=["SYS-T-AC12-"+s for s in suffixes]
    check_witness(chosen)
    sys.path[:0]=[str(ROOT/"tests/system"),str(BUILD.parent.parent)]
    from runtime import load_product
    approved_dir=ROOT/"integrations/20261126/W12-A12-readback"
    matcher=runpy.run_path(str(approved_dir/"contract_readback.py"),run_name="approved_offline_contract")["inspect_source"]()[0]
    approved=runpy.run_path(str(HERE/"approved_subset.py"),run_name="approved_business_observers")
    with load_product(BUILD) as tree:
        helpers=tree/"tests/system/acceptance/action_cases.py"
        helpers.parent.mkdir(exist_ok=True,parents=True)
        helpers.write_bytes((ROOT/"integrations/20261126/W12-A12/action_support.py").read_bytes())
        support=runpy.run_path(str(helpers),run_name="registered_business_fixture")
        import eaief.execution as built
        for node in chosen:observe(node,output/node/"witness-001",inputs,pg,support,approved,matcher,built)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3],Path(sys.argv[4]).resolve())
