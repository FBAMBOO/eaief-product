"""Independent native authority, signature and recovery control probes for the two decision pages."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from adapters.agent.reference.demo import demo
from decision_fixture import DecisionsFixture


def run(view,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(k,want,actual):
        checks.append(dict(case=k,expected=want,actual=actual,passed=want==actual))
    def denied(k,operation):
        try:operation()
        except (PermissionError,ValueError,RuntimeError):check(k,True,True)
        else:check(k,True,False)
    with TemporaryDirectory(prefix="eaief-independent-actions-",ignore_cleanup_errors=True) as scratch,demo(inputs,pg,Path(scratch)/"host") as h:
        f=DecisionsFixture(out,h["execution"])
        if view=="U06":
            actor=dict(tenant=f.tenant,actor="approver-a",role="approver")
            q,g=f.approval_request("reviewer-native-original")
            v=f.approval
            with closing(sqlite3.connect(f.source)) as native,native:
                native.execute("UPDATE approval_inbox SET request_signature=? WHERE id=?",(bytes(64),q["operation"]))
            rows=v.list(actor)
            check("damaged requester proof never advertised as pending or approved",False,any(r["id"]==q["operation"] and r["state"] in ("pending","approved") for r in rows))
            denied("damaged original cannot be approved",lambda:v.execute(actor,"approve",q["operation"],1,{}))
            with closing(sqlite3.connect(f.source)) as native:
                check("no stored new grant after corrupt signature",0,native.execute("SELECT count(*) FROM approval_inbox WHERE id=? AND approval_signature IS NOT NULL",(q["operation"],)).fetchone()[0])
            q2,g2=f.approval_request("changed-grant")
            changed=dict(g2,max_quantity=9)
            with closing(sqlite3.connect(f.source)) as native,native:
                native.execute("UPDATE approval_inbox SET grant=? WHERE id=?",(rfc8785.dumps(changed),q2["operation"]))
            denied("grant no longer agrees with original queued digest",lambda:v.execute(actor,"approve",q2["operation"],1,{}))
            q3,g3=f.approval_request("role-control")
            denied("other approver cannot authorize",lambda:v.execute(dict(actor,actor="other-approver"),"approve",q3["operation"],1,{}))
            check("valid request on native source",2,v.execute(actor,"approve",q3["operation"],1,{})["revision"])
            check("native gate uses valid receipt once","committed",f.execute_approved(q3["operation"]))
            check("native gate retry","already-committed",f.execute_approved(q3["operation"]))
            check("withdrawal of exact approved id","revoked",v.execute(actor,"revoke_approval",q3["operation"],2,{})["state"])
            check("withdrawn grant no longer eligible","denied",f.execute_approved(q3["operation"]))
        elif view=="U07":
            actor=dict(tenant=f.tenant,actor="operator",role="operator");v=f.view7
            unknown=f.operation("review-source-unknown","unknown_effect")
            verified=f.operation("review-native-verified","verified")
            ready=f.operation("review-native-prepared","prepared")
            def row(k):return next(r for r in v.list(actor) if r["id"]==k)
            before=row(unknown["intent"]);require_id=before["id"]
            check("actual unknown effect never rendered as verified","unknown_effect",before["source_state"])
            denied("unresolved source cannot create compensation",lambda:v.execute(actor,"request_compensation",require_id,before["revision"],{}))
            r=v.execute(actor,"reconcile_execution",require_id,before["revision"],{})
            check("empty native readback remains unknown","unknown_effect",r["source_state"])
            denied("stale revision after independent reconciliation",lambda:v.execute(actor,"reconcile_execution",require_id,before["revision"],{}))
            target=verified["intent"]
            old=row(target)
            comp=v.execute(actor,"request_compensation",target,old["revision"],{})
            check("request creates separate unapproved compensation","awaiting_separate_approval",comp["outcome"])
            check("separate native intent prepared","prepared",row(comp["linked_intent"])["source_state"])
            with f.br.source.observe() as native:
                effects=native.execute("SELECT intent FROM eaief_exec.receipts WHERE tenant=%s AND intent IN (%s,%s)",(f.tenant,target,comp["linked_intent"])).fetchall()
            check("independent source has only original committed operation",[target],[x[0] for x in effects])
            denied("separately authenticated nonowner cannot cancel",lambda:v.execute(dict(actor,actor="other-actor"),"cancel_task",ready["intent"],1,{}))
            rc=row(ready["intent"]);cancel=v.execute(actor,"cancel_task",rc["id"],rc["revision"],{})
            check("real workflow cancellation",True,"cancel" in cancel["outcome"])
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    print(view,len(checks),[r["case"] for r in checks if not r["passed"]])


if __name__=="__main__":run(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
