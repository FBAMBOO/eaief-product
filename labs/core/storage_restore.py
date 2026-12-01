"""Read an independently saved old projection after a real restart of our disposable cluster."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from time import perf_counter_ns

inp,out=map(lambda s:Path(s).resolve(),sys.argv[1:])
out.mkdir(parents=True,exist_ok=False)
pg=inp.parent/"core-pg/pgsql/bin";os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
sys.path.insert(0,str(inp/"E1/labs/service/code"))
from pg_local import isolated_pg
from psycopg import sql
rows=[]
def verify(case,want,got,**details):
    rows.append(dict(case=case,expected=want,actual=got,**details))
    if want!=got:raise AssertionError(rows[-1])
with isolated_pg(pg) as connect:
    roles=("reader_a","reader_b");pw={r:secrets.token_urlsafe(24) for r in roles}
    with connect() as c:
        directory=Path(c.execute("show data_directory").fetchone()[0]).resolve()
        assert directory.name=="data" and directory.parent.name.startswith("eaief-f2-pg-") and directory.parent.parent.samefile(Path(tempfile.gettempdir()))
        c.execute("create table head(tenant name,name text,epoch int,active boolean, primary key(tenant,name))")
        c.execute("create table projection(tenant name,name text,epoch int,from_t int,to_t int,value int,verified boolean,check(from_t<to_t))")
        c.execute("insert into head values ('reader_a','same',1,true),('reader_b','same',1,true)")
        c.execute("insert into projection values ('reader_a','same',1,0,10,42,true),('reader_b','same',1,0,10,17,true)")
        for role in roles:
            c.execute(sql.SQL("create role {} login nosuperuser nobypassrls password {}").format(sql.Identifier(role),sql.Literal(pw[role])))
        for table in ["head","projection"]:
            c.execute("alter table "+table+" enable row level security")
            c.execute("alter table "+table+" force row level security")
            c.execute("create policy owned on "+table+" using(tenant=current_user)")
            c.execute("grant select on "+table+" to reader_a,reader_b")
        frozen=c.execute("select tenant,name,epoch,from_t,to_t,value,verified from projection order by tenant").fetchall()
        port=c.execute("show port").fetchone()[0]
        c.execute("create table audit(tenant name,trace text,epoch int,primary key(tenant,trace))")
        c.execute("insert into audit values('reader_a','initial',1),('reader_b','initial',1)")
    def read(role,name="same"):
        with connect(role,pw[role]) as reader:
            values=reader.execute("""select p.value from head h join projection p using(tenant,name,epoch)
                       where h.tenant=current_user and h.name=%s and h.active is true and p.verified
                       and p.from_t<=5 and 5<p.to_t""",(name,)).fetchall()
            return values[0][0] if len(values)==1 else None
    verify("same_name_other_domain",[42,17],[read(r) for r in roles]);verify("missing_key",None,read(roles[0],"absent"))
    with connect() as c:
        c.execute("insert into projection values ('reader_a','same',1,2,8,43,true)")
    verify("overlap_is_ambiguous",None,read(roles[0]))
    with connect() as c:
        start=perf_counter_ns()
        with c.transaction():
            c.execute("update head set active=false,epoch=2 where tenant='reader_a'")
            c.execute("insert into audit values('reader_a','revoke',2)")
        with c.transaction(force_rollback=True):
            c.execute("update head set active=true,epoch=3 where tenant='reader_a'")
            c.execute("insert into audit values('reader_a','rolled-back',3)")
        with connect() as witness:
            verify("rollback_effect_and_audit",[(2,False,"initial",1),(2,False,"revoke",2)],
                   witness.execute("select h.epoch,h.active,a.trace,a.epoch from head h join audit a using(tenant) where h.tenant='reader_a' order by a.epoch").fetchall())
        verify("withdrawn",None,read(roles[0]),propagation_ms=(perf_counter_ns()-start)/1e6)
    start=perf_counter_ns()
    result=subprocess.run([pg/"pg_ctl.exe","-D",directory,"-m","fast","-w","restart"],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
    verify("restart_exit",0,result.returncode)
    with connect() as witness:
        verify("restart_effect_and_audit",[(2,False,"initial",1),(2,False,"revoke",2)],
               witness.execute("select h.epoch,h.active,a.trace,a.epoch from head h join audit a using(tenant) where h.tenant='reader_a' order by a.epoch").fetchall())
    verify("restart_preserves_withdrawal",None,read(roles[0]),restart_to_observed_ms=(perf_counter_ns()-start)/1e6)
    with connect() as c,c.transaction():
        c.execute("delete from projection")
        with c.cursor() as cur:cur.executemany("insert into projection values(%s,%s,%s,%s,%s,%s,%s)",frozen)
    verify("restored_obsolete_projection",None,read(roles[0]));verify("other_live_source",17,read(roles[1]))
    with connect() as c,c.transaction():
        c.execute("update head set active=true,epoch=3 where tenant='reader_a'")
        c.execute("insert into projection values('reader_a','same',3,0,10,59,true)")
    verify("republished_new_epoch",59,read(roles[0]))
(out/"raw.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows),"utf8")
