"""Read a delegated MIME message and its matching version in the local issue source."""
from contextlib import closing
from email import policy as mail_policy
from email.parser import BytesHeaderParser
from hashlib import sha256
import sqlite3

from ..scoped import ScopedSource, Unavailable, resource


def message(root,event):
    policy=event["source_policy"]
    readers=policy.get("scopes")
    mailbox=policy.get("mailbox")
    if not isinstance(readers,list) or not {"message:read","issue:read"}<=set(readers) or not isinstance(mailbox,str) or not mailbox:
        raise Unavailable("Current mailbox and issue delegation required")
    tenant,actor=event["delegated_tenant"],event["delegated_principal"]
    key,revision=event["source_key"],event["source_revision"]
    try:
        path=resource(root,policy.get("database"))
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db,db:
            db.execute("BEGIN")
            row=db.execute("SELECT revision,issue_id,file,message_sha256,deleted FROM messages "
                           "WHERE tenant=? AND principal=? AND mailbox=? AND message_id=?",(tenant,actor,mailbox,key)).fetchone()
            if not row or type(row[0]) is not int or row[0]!=revision or row[4]!=0 or not isinstance(row[1],str) or not row[1]:
                raise Unavailable("Mailbox message or issue version unavailable")
            with resource(root,row[2]).open("rb") as source:raw=source.read(65537)
            if not 0<len(raw)<=65536 or sha256(raw).hexdigest()!=row[3]:
                raise Unavailable("Message bytes differ from the source version")
            head=BytesHeaderParser(policy=mail_policy.default).parsebytes(raw)
            if head.defects or len(head.get_all("Message-ID",[]))!=1 or str(head["Message-ID"])!=key:
                raise Unavailable("Message identity differs from its mailbox record")
            decisions=db.execute("SELECT decision,revoked FROM decisions WHERE tenant=? AND issue_id=? AND message_id=? "
                                 "AND message_revision=? AND message_sha256=?",
                                 (tenant,row[1],key,revision,row[3])).fetchall()
            active={decision for decision,revoked in decisions if revoked==0}
            approved=active=={"approved"} and all(type(revoked) is int and revoked in (0,1) for _,revoked in decisions)
            return dict(issue=row[1],message=key,revision=revision,subject=str(head.get("Subject","")),
                        status="formal_decision" if approved else "discussion")
    except (OSError,sqlite3.Error,ValueError) as exc:
        raise Unavailable("Current local issue or mailbox unavailable") from exc


def open_source(catalog,native_root):
    return ScopedSource(catalog,native_root,"S08",message)
