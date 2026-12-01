"""Race real ProfileGate reads and stop a child after its native query but before settlement."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from threading import Barrier

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/"src"))
from eaief.gates.profiles import ProfileGate
from eaief.gates.profiles.wallet import DurableWallet

def worker(settings):
    task,token,authority,ledger,reads,die=settings
    service=ProfileGate(ROOT/".runtime/verified",authority,ledger,token=token,clock=lambda:101)
    original=service._source
    def trace(sql):
        if sql.startswith("SELECT requirement FROM probe_observations"):
            with Path(reads).open("a",encoding="ascii") as f:f.write("source-metadata-query\n")
    def observe(conn,*args):
        conn.set_trace_callback(trace)
        return original(conn,*args)
    service._source=observe
    if die:
        def crash(self,key,observed):
            os._exit(23)
        DurableWallet.settle=crash
    print(json.dumps(service.enrich(task,"G1")))

def exercise(work,task,source,check):
    authority=work/"gate-authority.sqlite"
    secret=secrets.token_urlsafe(24)
    source.execute("INSERT INTO grants SELECT ?,tenant,subject,task,stage,1,99999 FROM grants WHERE task=? AND stage='G1' LIMIT 1",
                   (sha256(secret.encode()).hexdigest(),task))
    def setup(tag):
        return [task,secret,str(authority),str(work/(tag+".sqlite")),str(work/(tag+".witness")),False]
    def invoke(settings):
        return subprocess.run([sys.executable,"-I","-B","-X","utf8",Path(__file__).resolve()],input=json.dumps(settings).encode(),
                              cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    def successful(p):
        if p.returncode:raise RuntimeError(p.stderr.decode("utf8","replace"))
        return json.loads(p.stdout)
    def reserves(s):
        with closing(sqlite3.connect(Path(s[3]).as_uri()+"?mode=ro",uri=True)) as db:
            return [json.loads(x[0]) for x in db.execute("SELECT detail FROM reserves")]
    sync=Barrier(2)
    s=setup("race")
    def go(_):sync.wait();return successful(invoke(s))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(go,(0,1)))
    check("T-AC07-N","two real worker processes compete on same last customer budget",
          sorted(len(r["reads"]) for r in results),[0,1])
    check("T-AC07-N","independent native metadata-query witness",len(Path(s[4]).read_text().splitlines()),1)
    check("T-AC07-N","both workers report incomplete and one charge",
          all(r["outcome"]=="blocked" and r["used"]["calls"]==1 for r in results),True)
    check("T-AC07-N","one durable settled reservation",[r["state"] for r in reserves(s)],["settled"])
    s=setup("crash")
    proc=invoke(s[:-1]+[True])
    check("T-AC07-R","process exits after source query before settlement",proc.returncode,23)
    pending,=reserves(s)
    check("T-AC07-R","reservation survives worker death with entire worst-case budget",
          [pending["state"],pending["reserved"]["calls"],len(Path(s[4]).read_text().splitlines())],["reserved",1,1])
    resumed=successful(invoke(s))
    check("T-AC07-R","restarted process retains gap, cannot resubmit or debit twice",
          [resumed["outcome"],resumed["reason"],resumed["used"]["calls"],resumed["reads"],len(resumed["unresolved"])>0],
          ["blocked","repeat",1,[],True])
    check("T-AC07-R","independent origin saw exactly one query over restart",len(Path(s[4]).read_text().splitlines()),1)
    return dict(race=results,pre_settlement_death=dict(exit=proc.returncode,pending=pending,resumed=resumed))

if __name__=="__main__":worker(json.load(sys.stdin))
