"""Exercise M13's live M09 reference against actual source artifacts and independent readbacks."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests/knowledge"),str(ROOT/"tests/validation")]
from authority_fixture import NativeKnowledge,SCOPE
from validation_fixture import validation_fixture


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    with validation_fixture(inputs,pg,out/"m09") as env:
        tenant=env["proposal"]["reference"]["tenant"]
        native=NativeKnowledge(out,tenants=(tenant,))
        doc,raw,val,app=native.content(tenant,"metric-snapshot",1)
        binding="sha256:"+sha256(rfc8785.dumps(doc)).hexdigest()
        subject,_,original_receipt=env["register"](binding)
        observation=env["validator"].evaluate(subject)
        assert observation["validation"]["status"]=="pass"
        external_ref=observation["reference"]
        with closing(sqlite3.connect(native.auth)) as db,db:
            original=db.execute("SELECT statement FROM attestations WHERE tenant=? AND kind=? AND id=? AND revision=?",val).fetchone()[0]
            statement=json.loads(original)
            statement["native_validation_ref"]=external_ref
            encoded=rfc8785.dumps(statement)
            db.execute("UPDATE attestations SET statement=?,signature=? WHERE tenant=? AND kind=? AND id=? AND revision=?",
                       (encoded,native.keys[tenant,"verifier"].sign(encoded),*val))
        def svc(role):
            return native.service(inputs,role,tenant,validation_reopen=env["validator"].reopen)
        svc("author").feedback(doc,raw)
        checks=[]
        def check(name,want,actual):
            checks.append(dict(case=name,expected=want,actual=actual,passed=want==actual))
            if want!=actual:raise AssertionError(checks[-1])
        def blocked(name,op):
            try:op()
            except (PermissionError,ValueError):check(name,True,True)
            else:check(name,True,False)
        blocked("scoped external origin requires current native M09 access",
                lambda:native.service(inputs,"verifier",tenant).transition("metric-snapshot",1,2,"verified",proof_ref=val))
        for i,(role,state,proof) in enumerate((("verifier","verified",val),("business_approver","accepted",app),
                                                ("publisher","active",None)),2):
            check("linked "+state,i+1,svc(role).transition("metric-snapshot",1,i,state,proof_ref=proof))
        check("published after genuine readback",sha256(raw).hexdigest(),sha256(svc("reader").read("metric-snapshot",1,SCOPE)).hexdigest())
        env["put"]("readback",subject,original_receipt,key=env["keys"]["artifact-writer"])
        blocked("M09 losing independent readback withdraws knowledge reuse",lambda:svc("reader").read("metric-snapshot",1,SCOPE))
        env["put"]("readback",subject,original_receipt)
        check("restored independent receipt reopens actual bytes",sha256(raw).hexdigest(),sha256(svc("reader").read("metric-snapshot",1,SCOPE)).hexdigest())
        (out/"checks.jsonl").write_text("".join(json.dumps(r)+"\n" for r in checks),encoding="utf8")
        (out/"joined.json").write_text(json.dumps(dict(knowledge_binding=binding,native_subject=subject,validation=observation,
                                           evidence_sha256=sha256(raw).hexdigest()),indent=2),encoding="utf8")
        print("Upstream M09 -> M13",len(checks))


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
