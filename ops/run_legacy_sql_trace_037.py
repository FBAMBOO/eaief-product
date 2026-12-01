"""Attach the passive SQLite authorizer at the first call on each fully initialized handle."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import parse_qs,urlsplit

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
import run_legacy_recovery_037 as original

AREA=original.RUN/"retry-001"


def child(home,database,target):
    sys.path.insert(0,str(home/"src"))
    from eaief.registry import TypeRegistry
    opens=[]
    handles={}
    def observe(event,args):
        if event=="sqlite3.connect":
            url=str(args[0])
            opens.append(dict(same_file=url.split("?",1)[0]==database.as_uri(),mode=parse_qs(urlsplit(url).query).get("mode")))
    def profile(frame,event,method):
        if event=="c_call" and getattr(method,"__name__",None)=="execute":
            db=getattr(method,"__self__",None)
            if isinstance(db,sqlite3.Connection) and db not in handles:
                trace=Counter()
                handles[db]=trace
                def observe_statement(op,first,second,namespace,trigger):
                    trace[(op,first or "",second or "",namespace or "")]+=1
                    return sqlite3.SQLITE_OK
                db.set_authorizer(observe_statement)
    actor=TypeRegistry(home/".runtime/verified/F11/contracts",database,sys.stdin.read())
    registered=json.loads((AREA/"registration.json").read_bytes())
    sys.addaudithook(observe)
    sys.setprofile(profile)
    start=original.now()
    try:
        source=actor.read(registered["object_id"],1)
        preview=actor.preview(registered["object_id"],1)
    finally:
        sys.setprofile(None)
    result=dict(registration_sha256=sha256((AREA/"registration.json").read_bytes()).hexdigest(),pid=os.getpid(),
        started=start,ended=original.now(),database_sha256=sha256(database.read_bytes()).hexdigest(),source=source,
        preview=preview,connections=opens,sqlite_vm=[[[*key,count] for key,count in sorted(trace.items())] for trace in handles.values()])
    with target.open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2,sort_keys=True)


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        child(*(Path(v).resolve() for v in sys.argv[2:]))
    else:
        from verify_system_reuse import ref
        from verify_system_root_causes_025 import immutable
        AREA.mkdir(parents=True,exist_ok=True)
        failure=original.RUN/"cold-0.log"
        assert b"Base Connection.__init__ not called" in failure.read_bytes()
        immutable(AREA/"retry.json",dict(initial_registration=ref(original.RUN/"registration.json"),
            initial_diagnostic=ref(failure),initial_driver=ref(original.SELF),driver=ref(SELF),
            repair="Observe each connection's first execute after initialization, preserving the real SQL and all native authorization decisions."))
        original.SELF=SELF
        original.RUN=AREA
        print(original.main())
