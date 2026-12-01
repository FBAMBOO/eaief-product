"""Record the dispatch and oracle before/after a fresh run of the exact registered report test driver."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import engineering
from matrix import ROOT,now,pin,write
from candidate_env import stage

def run(out,validator):
    base=ROOT/"evidence/reference-revision/20261130"
    auth=base/"admission/entry-intake-004/ENTRY-I-REPORT-authorization.json"
    authorization=json.loads(auth.read_bytes());grant=authorization["grant"]
    def verified(reference):
        p=ROOT/reference["path"];assert pin(p.read_bytes())==reference["sha256"];return p
    def state():
        pointer=json.loads((base/"dispatch/current.json").read_bytes())
        ledger=json.loads(verified(pointer["ledger"]).read_bytes())
        gates={k:ledger["nodes"][k] for k in ("ENTRY-I-REPORT","TRIAL-I-REPORT")}
        assert gates["ENTRY-I-REPORT"]["state"]=="ACCEPTED" and gates["TRIAL-I-REPORT"]["state"]=="READY"
        t=now();assert grant["from"]<=t<grant["until"]
        return dict(at=t,gates=gates,ledger=pointer["ledger"],permit_sha256=pin(auth.read_bytes()),
                    candidate=grant["candidate"],oracle=grant["oracle"])
    out.mkdir(parents=True,exist_ok=False)
    write(out/"start.json",state())
    candidate=verified(grant["candidate"]);oracle=json.loads(verified(grant["oracle"]).read_bytes())
    assert verified(oracle["source_gold"])==base/"f3-independent-seal-001/gold.json"
    asset=json.loads(verified(authorization["original"]).read_bytes())
    assert asset["runner_sha256"]==pin(Path(engineering.__file__).read_bytes())
    with TemporaryDirectory(prefix="eaief-admitted-stage-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();stage(home,"trial")
        subprocess.run([sys.executable,"-I","-B","-X","utf8",home/"tests/reference_revision/f4/admitted_report.py","--worker",out,validator],cwd=home,check=True)
    write(out/"finish.json",dict(**state(),sources=json.loads((out/"source-index.json").read_bytes()),runner_sha256=asset["runner_sha256"],
            native_outputs={p.name:pin(p.read_bytes()) for p in (out/"run").iterdir()}))

def execute(out,validator):
    retained={}
    def snapshot(name,path):
        target=out/(name+".sqlite")
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(target)) as replica:
            src.backup(replica)
        retained[name]=dict(path=target.name,sha256=pin(target.read_bytes()))
    create=engineering.baseline.create_source
    def retain_old(work,rev):
        obj=create(work,rev);snapshot(rev,obj.database);return obj
    new=engineering.LocalSource
    def retain_new(*args,**kwargs):
        obj=new(*args,**kwargs);snapshot("leap",obj.database);return obj
    engineering.baseline.create_source=retain_old;engineering.LocalSource=retain_new
    try:engineering.run(out/"run",validator)
    finally:engineering.baseline.create_source=create;engineering.LocalSource=new
    write(out/"source-index.json",retained)

if __name__=="__main__":
    if sys.argv[1]=="--worker":execute(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
    else:run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
