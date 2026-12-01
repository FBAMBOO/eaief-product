"""Read a synthetic receiver before and after source deletion, purpose change and restore."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory


def run(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/knowledge")]
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    with TemporaryDirectory(dir=home) as scratch:
        work=Path(scratch)
        authority=NativeKnowledge(work)
        receiver=work/"separate-recipient.sqlite"
        initialize_projection("external-recipient",receiver)
        key="synthetic approved shift note"
        now=[10]
        def service(role):
            return authority.service(home/".runtime/verified",role,"tenant-A",clock=lambda:now[0])
        def client(role):
            return KnowledgeConsumers(service(role),{"external-recipient":receiver})
        def ledger():
            with closing(sqlite3.connect(receiver.as_uri()+"?mode=ro",uri=True)) as db:
                return [dict(recipient=r[0],principal=r[1],scope=json.loads(r[2]),received_at=r[3],digest=r[4])
                        for r in db.execute("SELECT recipient,principal,scope,received_at,body_sha256 FROM disclosures ORDER BY seq")]
        doc,body,val,approval=authority.content("tenant-A",key,1)
        service("author").feedback(doc,body)
        service("verifier").transition(key,1,2,"verified",proof_ref=val)
        service("business_approver").transition(key,1,3,"accepted",proof_ref=approval)
        service("publisher").transition(key,1,4,"active")
        reader=client("reader")
        reader.cache("external-recipient",key,1,SCOPE)
        before=ledger()
        assert len(before)==1 and before[0]["digest"]==sha256(body).hexdigest() and before[0]["scope"]==list(SCOPE)
        backup=work/"safekept.sqlite"
        with closing(sqlite3.connect(receiver)) as src,closing(sqlite3.connect(backup)) as dest:
            src.backup(dest)
        changed=(*SCOPE[:2],"staffing")
        refused={}
        def check_refusal(label,operation):
            try: operation()
            except PermissionError as exc: refused[label]=str(exc)
            else: raise AssertionError(label)
        check_refusal("changed_purpose_before_delete",lambda:reader.cache("external-recipient",key,1,changed))
        now[0]=11
        with closing(sqlite3.connect(authority.auth)) as src,src:
            removed=src.execute("DELETE FROM source_objects WHERE tenant=? AND kind=? AND id=? AND revision=?",doc["claim_ref"]).rowcount
            assert removed==1
        check_refusal("deleted_source_existing_scope",lambda:reader.read("external-recipient",key,1,SCOPE))
        # Re-open the product with fresh service and database handles against the same native objects.
        restored=client("reader")
        admitted=restored.restore("external-recipient",backup)
        check_refusal("different_purpose_after_restore",lambda:restored.cache("external-recipient",key,1,changed))
        check_refusal("original_purpose_after_restore",lambda:restored.read("external-recipient",key,1,SCOPE))
        with closing(sqlite3.connect(receiver.as_uri()+"?mode=ro",uri=True)) as db:
            count=db.execute("SELECT count(*) FROM projection").fetchone()[0]
        after=ledger()
        assert admitted==count==0 and before==after
        result=dict(initial=before,after=after,removed_source_rows=removed,restored=admitted,physical_rows=count,
                    requested_scope=changed,refusals=refused,source_claim=doc["claim_ref"],fixture_time=now[0])
        (out/"native.json").write_text(json.dumps(result,indent=2),"utf8")


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
