"""Read a scope-bound expert answer against independent local role, confirmation and expiry records."""
from time import time
from ..native_records import port,read_db,require


def project(root,event,row,policy):
    ticket=event["source_key"]
    require(row["ticket"]==ticket and isinstance(policy["scope"],str) and policy["scope"].strip()
            and row["scope"]==policy["scope"],"expert response scope")
    now=int(time())
    with read_db(root,policy["record_store"]) as db:
        state=db.execute("SELECT revision,state FROM expert_ticket WHERE tenant=? AND ticket=? AND scope=?",
                         (event["delegated_tenant"],ticket,row["scope"])).fetchall()
        require(state==[(event["source_revision"],"confirmed")],"expert ticket reopened or superseded")
        rows=db.execute("SELECT a.principal,a.claim,a.expires,a.approved,r.role,r.expires FROM expert_answer a "
                        "LEFT JOIN expert_role r ON (r.tenant,r.principal,r.scope)=(a.tenant,a.principal,a.scope) "
                        "WHERE a.tenant=? AND a.ticket=? AND a.revision=? AND a.scope=?",
                        (event["delegated_tenant"],ticket,event["source_revision"],row["scope"])).fetchall()
    require(rows and all(isinstance(principal,str) and principal.strip() and isinstance(answer,str) and answer.strip() and type(expiry) is int and expiry>now
                         and approved==1 and role=="approved-expert" and type(role_expiry) is int and role_expiry>now
                         for principal,answer,expiry,approved,role,role_expiry in rows),"unverified, expired or reopened expert response")
    require(len(set(r[1] for r in rows))==1,"unresolved expert conflict")
    return dict(ticket=ticket,claim=rows[0][1],scope=row["scope"],principals=sorted({r[0] for r in rows}),
                expires=min(min(r[2],r[5]) for r in rows))


def open_source(catalog,native_root):
    return port(catalog,native_root,"S14",project)
