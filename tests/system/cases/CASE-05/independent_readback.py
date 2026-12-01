"""Cross-check CASE-05 against a second target, same-key tenants and native PG readback."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/system"),str(ROOT/"tests/execution")]
from broker_fixture import execution_fixture
from eaief.reconciliation import Reconciler
from permit_guard import start,finish


def run(inputs,pg,out):
    began=start("W12-T09");out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(k,expected,actual):
        checks.append(dict(case=k,expected=expected,actual=actual,passed=actual==expected))
        assert checks[-1]["passed"],checks[-1]
    with execution_fixture(inputs,pg,out/"local") as f:
        a,b="site_east","site_west"
        key="independent-order";intent="receipt-cross-check"
        for t,initial in [(a,5),(b,11)]:
            f["register"](key,tenant=t,value=initial)
        br=f["client"](a,"operator")
        def source(tenant):
            with f["witness"]() as origin:
                v=origin.execute("SELECT value,revision FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(tenant,key)).fetchone()
                history=origin.execute("SELECT intent,before_value,after_value,revision,request_sha256 FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision",(tenant,key)).fetchall()
                issuer=origin.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
            return dict(value=list(v),receipts=[list(row) for row in history],observer=list(issuer))
        q=f["request"](key,intent,value=9)
        current=f["validated"](q);signed=f["approve"](q,current)
        other=f["approve"](q,current,tenant=b)
        check("separate tenant signing authority declined","denied",br.submit(q,current,other))
        check("no effect after independent issuer refusal",[],source(a)["receipts"])
        # Use a new request as the original refusal is retained.
        q=f["request"](key,"fresh"+intent,value=9);current=f["validated"](q);signed=f["approve"](q,current)
        rec=Reconciler(br);check("accepted into recovery ledger","prepared",rec.prepare(q))
        sender=br.source.submit
        calls=[]
        def disconnected(request,grant):
            calls.append(sender(request,grant));raise OSError("independent receiver committed then response interrupted")
        br.source.submit=disconnected
        check("caller cannot infer result after cutoff","unknown_effect",br.submit(q,current,signed))
        br.source.submit=sender
        after=source(a)
        check("native separate observer",["m11_observe","on"],after["observer"])
        check("record after prior value five",[9,2],after["value"])
        check("one native receipt with exact value",[["fresh"+intent,5,9,2]],[r[:4] for r in after["receipts"]])
        check("different tenant with identical key unchanged",[11,1],source(b)["value"])
        check("different tenant has no receipt",[],source(b)["receipts"])
        restarted=f["client"](a,"operator")
        original=restarted.readback(a,q["intent"])
        check("fresh broker reads original committed row","verified",original["state"])
        check("replay returns existing verified result","verified",restarted.submit(q,current,signed))
        check("repetition does not create another row",after["receipts"],source(a)["receipts"])
        check("only one actual source invocation",["accepted"],calls)
        before=source(a)
        stale=f["request"](key,"old-target",value=2,revision=1)
        stale_ref=f["validated"](stale);stale_grant=f["approve"](stale,stale_ref)
        check("old business version refuses independent approval","denied",restarted.submit(stale,stale_ref,stale_grant))
        check("no speculative compensation or second source write",before,source(a))
    end=finish("W12-T09",began)
    (out/"checks.json").write_text(json.dumps(dict(entry=began,exit=end,checks=checks),ensure_ascii=False,indent=2)+"\n","utf8")
    print(len(checks),sha256((out/"checks.json").read_bytes()).hexdigest())


if __name__=="__main__":run(*(Path(v).resolve() for v in sys.argv[1:]))
