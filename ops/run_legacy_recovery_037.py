"""Open legal v1 data in the formal package before and after a physical SQLite backup."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

SELF=Path(__file__).resolve()
ROOT=SELF.parents[1]
BASE=ROOT/"evidence/system-revision/005"
RUN=BASE/"remediation-037/node-work/legacy-recovery"
TEMP=(Path(os.environ["LOCALAPPDATA"])/"Temp").resolve()
now=lambda:datetime.now(timezone.utc).isoformat()


def child(home,database,target):
    sys.path.insert(0,str(home/"src"))
    from eaief.registry import TypeRegistry
    from urllib.parse import parse_qs,urlsplit
    traces=[]
    opened=[]
    def authorizer(op,first,second,db,trigger):
        # The SQLite callback returns OK for every action. It records names, never bound data.
        current=traces[-1]
        current[(op,first or "",second or "",db or "")]+=1
        return sqlite3.SQLITE_OK
    def observe(event,args):
        if event=="sqlite3.connect":
            url=str(args[0])
            opened.append(dict(same_file=url.split("?",1)[0]==database.as_uri(),mode=parse_qs(urlsplit(url).query).get("mode")))
        elif event=="sqlite3.connect/handle":
            traces.append(Counter())
            args[0].set_authorizer(authorizer)
    sys.addaudithook(observe)
    actor=TypeRegistry(home/".runtime/verified/F11/contracts",database,sys.stdin.read())
    registered=json.loads((RUN/"registration.json").read_bytes())
    start=now()
    original=actor.read(registered["object_id"],1)
    proposal=actor.preview(registered["object_id"],1)
    result=dict(registration_sha256=sha256((RUN/"registration.json").read_bytes()).hexdigest(),pid=os.getpid(),
        started=start,ended=now(),database_sha256=sha256(database.read_bytes()).hexdigest(),source=original,preview=proposal,
        connections=opened,sqlite_vm=[[[*key,count] for key,count in sorted(trace.items())] for trace in traces])
    with target.open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2,sort_keys=True)


def main():
    sys.path[:0]=[str(SELF.parent),str(ROOT/"tests/reference_revision/f4")]
    import candidate_env
    from verify_system_reuse import checked,read,ref
    from verify_system_root_causes_025 import immutable
    RUN.mkdir(parents=True,exist_ok=True)
    prior=ref(BASE/"remediation-025/source-acceptance/run-001/independent-review.json")
    old=read(checked(prior))
    fixture,=[p for p in old["sources"] if p["path"].endswith("/registry.sqlite")]
    source,=[p for p in old["sources"] if p["path"].endswith("/proposal.json")]
    obj=read(checked(source))["input"]["id"]
    fn=RUN/"registration.json"
    reg=immutable(fn,dict(registered_at=read(fn)["registered_at"] if fn.exists() else now(),candidate=old["candidate"],
        driver=ref(SELF),dataset=fixture,proposal=source,object_id=obj,prior=prior,previous_preview=ref(BASE/"review/source-legal-preview-034.json"),
        case="SYS-T-AC02-N",rule="From the prior 024 legal v1 store, provision only its already-authorized local reader and preview permissions. Read and preview using official 024 before and after physical online backup, in separate service processes. Observe the actual SQLite authorization callback and open flags. Independently compare source, preview, table rows, VM operation types, physical directory bytes and absence of persisted migration events."))
    end=RUN/"end.json"
    if end.exists():
        data=read(end)
        assert data["registration"]==reg
        for item in data["raw"]:
            checked(item)
        return ref(end)
    started=now()
    dbs=[RUN/folder/"registry.sqlite" for folder in ("source","recovered")]
    for p in dbs:
        p.parent.mkdir(exist_ok=False)
    shutil.copyfile(checked(fixture),dbs[0])
    token=secrets.token_urlsafe(32)
    ttl=int(time())+3600
    with closing(sqlite3.connect(dbs[0])) as conn,conn:
        [principal]=conn.execute("select distinct tenant,actor,role,environment from session_binding where actor='SIM:operator'")
        assert principal==("SIM","SIM:operator","schema_steward","SIM")
        conn.execute("insert into session_binding values(?,?,?,?,?,?)",(sha256(token.encode()).hexdigest(),*principal,ttl))
        assert conn.execute("update resource_grant set expires=? where tenant='SIM' and actor='SIM:operator' and operation in ('read','migrate') and resource=?",(ttl,obj)).rowcount==2
        assert conn.execute("update ref_reader set expires=? where tenant='SIM' and actor='SIM:operator'",(ttl,)).rowcount>0
    def inventory(db):
        return {p.name:sha256(p.read_bytes()).hexdigest() for p in db.parent.iterdir()}
    captures=[]
    with TemporaryDirectory(prefix="eaief-037-legal-recovery-",ignore_cleanup_errors=True) as work:
        home=Path(work).resolve()
        candidate_env.CANDIDATE=checked(old["candidate"])
        candidate_env.stage(home,"trial")
        for index,db in enumerate(dbs):
            if index:
                with closing(sqlite3.connect(dbs[0].as_uri()+"?mode=ro",uri=True)) as inp,closing(sqlite3.connect(db)) as dest:
                    inp.backup(dest)
            before=inventory(db)
            path=RUN/("cold-%s.json"%index)
            proc=subprocess.run([TEMP/"e3q11a/service/python.exe","-I","-B","-X","utf8",SELF,"child",home,db,path],
                                cwd=home,input=token.encode(),capture_output=True,timeout=90)
            (RUN/("cold-%s.log"%index)).write_bytes(proc.stdout+proc.stderr)
            proc.check_returncode()
            captures.append(dict(database=ref(db),response=ref(path),before=before,after=inventory(db)))
    return immutable(end,dict(registration=reg,candidate=old["candidate"],started_at=started,ended_at=now(),
                              stages=captures,raw=[p[k] for p in captures for k in ("database","response")]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        child(*(Path(v).resolve() for v in sys.argv[2:]))
    else:
        print(main())
