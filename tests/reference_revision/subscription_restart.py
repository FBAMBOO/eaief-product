"""Interrupt a real isolated subscription sender before commit and after commit before reply."""
from contextlib import closing, contextmanager
from hashlib import sha256
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from time import time
from types import SimpleNamespace
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
TEMP=Path(gettempdir())


def child():
    cfg=json.loads(sys.stdin.readline())
    sys.path[:0]=[cfg["package"],str(Path(cfg["package"])/"src")]
    from adapters.engineering import EngineeringReports
    from adapters.analytics import LocalSource
    def request(op):
        print(json.dumps({"request":op}),flush=True)
        answer=json.loads(sys.stdin.readline())
        return answer["response"]
    class Planner:
        def reopen(self,reference):
            assert reference==cfg["reference"]
            return request("plan")
    class Registry:
        @contextmanager
        def _session(self):
            yield None,request("actor")
    planner=Planner()
    planner.contexts=SimpleNamespace(catalog=SimpleNamespace(registry=Registry()))
    sources={k:LocalSource(**dict(v,database=Path(v["database"]))) for k,v in cfg["sources"].items()}
    api=EngineeringReports(planner,**cfg["parameters"],sources=sources)
    code=getattr(EngineeringReports,"_deliver_to_subscriber",EngineeringReports.deliver_subscription)
    lines,first=inspect.getsourcelines(code)
    target=first+next(i for i,line in enumerate(lines) if 'db.execute("INSERT INTO sent_subscription VALUES' in line)
    def stop(frame,event,arg):
        if frame.f_code is code.__code__ and event=="line" and frame.f_lineno==target:
            os._exit(73)
        return stop
    if cfg["fault"]=="precommit":sys.settrace(stop)
    api.deliver_subscription(cfg["reference"],"A",cfg["version"],"restart")
    os._exit(74)


def interrupt(api,ref,ver,fault,package):
    params=dict(verified=str(api.verified),native_python=str(api.native),validator_python=str(api.verifier),
        packages=str(api.packages),schemas=str(api.schemas),workdir=str(api.workdir),authority=str(api.authority),
        repository=api.repo,repository_path=str(api.checkout),base_commit=api.base)
    sources={k:dict(vars(v),database=str(v.database)) for k,v in api.sources.items()}
    cfg=dict(parameters=params,package=str(package),reference=ref,version=ver,fault=fault,sources=sources)
    with subprocess.Popen([sys.executable,"-I","-B",__file__,"--child"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,encoding="utf8") as proc:
        proc.stdin.write(json.dumps(cfg)+"\n");proc.stdin.flush()
        calls=[]
        for line in proc.stdout:
            op=json.loads(line)["request"];calls.append(op)
            if op=="plan":
                answer=api.planner.reopen(ref)
            else:
                assert op=="actor"
                with api.planner.contexts.catalog.registry._session() as (_,actual):
                    answer=list(actual[:3])
            proc.stdin.write(json.dumps({"response":answer})+"\n");proc.stdin.flush()
        assert proc.wait(timeout=60)==(73 if fault=="precommit" else 74),proc.stderr.read()
        return dict(fault=fault,exit=proc.returncode,live_parent_authority_calls=calls)


def observe(inbox,ledger):
    read=lambda path:closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True))
    with read(inbox) as db:
        rows=db.execute("SELECT release_seq,version,content_sha256,workbook FROM report_delivery ORDER BY release_seq").fetchall()
    with read(ledger) as db:
        exists=db.execute("SELECT 1 FROM sqlite_schema WHERE name='sent_subscription'").fetchone()
        sent=db.execute("SELECT release_seq,sha256 FROM sent_subscription WHERE subscription='restart' ORDER BY release_seq").fetchall() if exists else []
    assert [(seq,sha256(body).hexdigest()) for seq,_,_,body in rows]==sent
    return [dict(seq=seq,version=ver,sha256=pin) for seq,ver,pin,_ in rows]


def run(out,validator,candidate):
    sys.path.insert(0,str(ROOT/"tests/engineering"))
    from reports import run as exercise
    out.mkdir(parents=True,exist_ok=False)
    inbox=out/"recipient.sqlite";events=[]
    with TemporaryDirectory(prefix="eaief-send-restart-",ignore_cleanup_errors=True) as work:
        work=Path(work).resolve();home=work/"package";home.mkdir()
        with ZipFile(candidate) as z:
            for k,pin in json.loads(z.read("inventory.json")).items():
                f=(home/k).resolve();raw=z.read(k)
                assert f.is_relative_to(home) and sha256(raw).hexdigest()==pin
                f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(raw)
            for k in ["adapters/engineering/__init__.py","adapters/engineering/build.py","adapters/engineering/verify.py",
                      "adapters/engineering/subscription.sql","adapters/engineering/policy.sql","adapters/analytics/periods.py"]:
                assert (ROOT/k).read_bytes()==z.read(k)
        with closing(sqlite3.connect(inbox)) as db,db:
            db.executescript((home/"adapters/engineering/subscription.sql").read_text())
            db.execute("INSERT INTO inbox_identity VALUES('crash-test-recipient')")
        def hook(api,ref,ver,stage):
            if stage=="rollback":return
            if stage=="initial":
                at=int(time())
                with closing(sqlite3.connect(api.authority)) as db,db:
                    db.execute("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",(ref["tenant"],"analyst","A","restart",
                               "crash-test-recipient",str(inbox),at-1,at+300,2))
            before=observe(inbox,api.ledger)
            receipt=interrupt(api,ref,ver,"precommit" if stage=="initial" else "lost_reply",home)
            after=observe(inbox,api.ledger)
            assert len(after)==len(before)+(stage=="update")
            first=api.deliver_subscription(ref,"A",ver,"restart")
            assert api.deliver_subscription(ref,"A",ver,"restart")==first
            final=observe(inbox,api.ledger)
            assert len(final)==len(before)+1 and final[-1]["sha256"]==first["sha256"]
            events.append(dict(stage=stage,interrupted=receipt,before=before,after=after,retried=final))
        exercise(ROOT/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",TEMP/"e3q11c/dbt/python.exe",
                 validator,TEMP/"eaief_e2_reportviewer_packages",TEMP/"eaief-e3-rdl-schema-1125",work/"native",observe_release=hook)
    assert len(events)==2
    (out/"readback.json").write_text(json.dumps(dict(candidate_sha256=sha256(candidate.read_bytes()).hexdigest(),
       events=events,receiver_sha256=sha256(inbox.read_bytes()).hexdigest(),
       scope="Dedicated sender subprocess uses packaged production adapter and forwards only the current actual plan/session reads to its parent. The OS exit leaves no successful sender reply."),indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    if sys.argv[1]=="--child":child()
    else:run(*(Path(arg).resolve() for arg in sys.argv[1:]))
