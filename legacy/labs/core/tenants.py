"""Compare explicit tenant keys, RLS-only reads and physically separate tenant databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import sys
import time

from psycopg import sql, errors

inputs=Path(sys.argv[1]).resolve()
out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=False)
sys.path.insert(0,str(inputs/"E1/labs/service/code"))
from pg_local import isolated_pg

pg=inputs.parent/"core-pg/pgsql/bin"
os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
ddl="""create table item(tenant name not null,id bigint not null,version integer not null,
active boolean, verified boolean not null, valid_from int not null,valid_to int not null,
primary key(tenant,id),check(valid_from<valid_to))"""
predicate="id=%s and active is true and verified and valid_from<=10 and 10<valid_to"
roles=("core_a","core_b")
records=[]
def check(case,expected,actual,**meta):
    r=dict(case=case,expected=expected,actual=actual,passed=expected==actual,**meta)
    records.append(r)
    if not r["passed"]:raise AssertionError(r)
def timed(conn,q,params=()):
    start=time.perf_counter_ns()
    result=conn.execute(q,params).fetchall()
    return result,(time.perf_counter_ns()-start)/1e6
def ids(scale):
    return [1,scale//2,scale,scale+1]
with isolated_pg(pg) as connect, ExitStack() as stack:
    admin=stack.enter_context(connect())
    version=admin.execute("show server_version_num").fetchone()[0]
    check("version","160016",version)
    admin.execute(ddl)
    audit_ddl="create table audit(tenant name not null, trace text not null, version int not null, primary key(tenant,trace))"
    admin.execute(audit_ddl)
    admin.execute("alter table audit enable row level security")
    admin.execute("alter table audit force row level security")
    admin.execute("create policy own on audit using(tenant=current_user) with check(tenant=current_user)")
    admin.execute("alter table item enable row level security")
    admin.execute("alter table item force row level security")
    admin.execute("create policy own on item using(tenant=current_user) with check(tenant=current_user)")
    users={}; separate={}
    for role in roles:
        pwd=secrets.token_urlsafe(24)
        ident=sql.Identifier(role)
        admin.execute(sql.SQL("create role {} login nosuperuser nobypassrls password {}").format(ident,sql.Literal(pwd)))
        admin.execute(sql.SQL("grant select, update on item to {}").format(ident))
        db=sql.Identifier(role+"_ref")
        admin.execute(sql.SQL("create database {}").format(db))
        admin.execute(sql.SQL("revoke connect on database {} from public").format(db))
        admin.execute(sql.SQL("grant connect on database {} to {}").format(db,ident))
        owner=stack.enter_context(connect(db=role+"_ref"))
        owner.execute(ddl)
        owner.execute(audit_ddl)
        admin.execute(sql.SQL("grant insert,select on audit to {}").format(ident))
        owner.execute(sql.SQL("grant select,insert on audit to {}").format(ident))
        owner.execute(sql.SQL("grant update(version) on item to {}").format(ident))
        owner.execute(sql.SQL("grant select on item to {}").format(ident))
        separate[role]=(owner,stack.enter_context(connect(role,pwd,db=role+"_ref")))
        users[role]=stack.enter_context(connect(role,pwd))
    for scale in (1000,100000,1000000):
        admin.execute("truncate item")
        for index,role in enumerate(roles):
            owner,_=separate[role]
            owner.execute("truncate item")
            seed="insert into item select %s,i,%s,true,true,1,20 from generate_series(1,%s) i"
            tic=time.perf_counter_ns()
            admin.execute(seed,(role,index+1,scale))
            shared_build=(time.perf_counter_ns()-tic)/1e6
            tic=time.perf_counter_ns()
            owner.execute(seed,(role,index+1,scale))
            single_build=(time.perf_counter_ns()-tic)/1e6
            records.append(dict(case="build",size_per_tenant=scale,tenant=role,shared_ms=shared_build,separate_ms=single_build))
        def probe(role):
            c=users[role];ref=separate[role][1]; other=next(r for r in roles if r!=role)
            for key in ids(scale):
                want=[(role,key,roles.index(role)+1)] if key<=scale else []
                for name,conn,clauses,args in [
                    ("explicit",c,"tenant=%s and "+predicate,(role,key)),
                    ("rls",c,predicate,(key,)),("separate",ref,predicate,(key,)),
                    ("other",c,"tenant=%s and "+predicate,(other,key))]:
                    got,dt=timed(conn,"select tenant,id,version from item where "+clauses,args)
                    check(name,[] if name=="other" else want,got,tenant=role,key=key,size=scale,ms=dt)
            with c.transaction(force_rollback=True):
                changes=c.execute("update item set version=version+1 where tenant=%s and id=1",(other,))
                check("cross_update",0,changes.rowcount,tenant=role)
                updates=c.execute("update item set version=version+1 where tenant=%s and id=1",(role,))
                check("own_update",1,updates.rowcount,tenant=role)
        with ThreadPoolExecutor(2) as pool:list(pool.map(probe,roles))
        # Compare the same durable operation and stable key under four access paths.
        for role in roles:
            ref_owner,ref_reader=separate[role]
            key=scale-2
            for sequence in range(8):
                variants=[("ordinary-key",admin,True),("explicit-rls",users[role],True),
                          ("rls-only",users[role],False),("separate-db",ref_reader,True)]
                for variant,conn,use_key in (variants if sequence%2==0 else variants[::-1]):
                    where="tenant=%s and id=%s" if use_key else "id=%s"
                    params=(role,key) if use_key else (key,)
                    before,read_ms=timed(conn,"select version from item where "+where,params)
                    assert len(before)==1
                    target=before[0][0]+1; trace=f"{scale}-{sequence}-{variant}"
                    start=time.perf_counter_ns()
                    with conn.transaction():
                        write=conn.execute("update item set version=version+1 where "+where+" returning version",params).fetchone()
                        conn.execute("insert into audit values (%s,%s,%s)",(role,trace,write[0]))
                    commit_ms=(time.perf_counter_ns()-start)/1e6
                    observer=ref_owner if variant=="separate-db" else admin
                    observed=observer.execute("select i.version,a.version from item i join audit a using(tenant) where i.tenant=%s and i.id=%s and a.trace=%s",(role,key,trace)).fetchone()
                    check("matched_durable_read_write",(target,target),observed,trace=trace,tenant=role,size=scale,variant=variant,
                          key=key,ordinary_read_ms=read_ms,write_and_audit_commit_ms=commit_ms,read_version=before[0][0])
        with connect() as witness:
            check("rollback witness",[(r,roles.index(r)+1) for r in roles],witness.execute("select tenant,version from item where id=1 order by tenant").fetchall(),size=scale)
        for role in roles:
            c=users[role]
            for change in ["active=null","active=false","verified=false","valid_to=8"]:
                with c.transaction(force_rollback=True):
                    c.execute("update item set "+change+" where id=1")
                    check(change,[],c.execute("select version from item where "+predicate,(1,)).fetchall(),tenant=role)
            try:
                c.execute("update item set valid_from=21 where id=1")
            except errors.CheckViolation:
                check("inverted_interval","23514","23514",tenant=role)
            else:raise AssertionError("inverted interval was accepted")
            start=time.perf_counter_ns()
            c.execute("update item set active=false,version=version+1 where id=1")
            old=c.execute("update item set active=true where id=1 and version=%s",(roles.index(role)+1,)).rowcount
            check("obsolete_writer_after_withdrawal",0,old,tenant=role,ms=(time.perf_counter_ns()-start)/1e6)
            check("authoritative_after_withdrawal",[],c.execute("select version from item where "+predicate,(1,)).fetchall(),tenant=role)
    records.append(dict(case="snapshot",scope="fresh isolated 16.16 instance; synthetic data and roles",unit="milliseconds"))
(out/"raw.jsonl").write_text("".join(json.dumps(x)+"\n" for x in records),encoding="utf8")

