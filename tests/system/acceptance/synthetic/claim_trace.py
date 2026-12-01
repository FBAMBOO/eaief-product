"""Recompute retained producer signatures and follow source/approval/tool traces without executing any action."""
from copy import deepcopy
from contextlib import closing
from tempfile import TemporaryDirectory
import secrets
import sqlite3
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/"src"))
from eaief.audit.claims import ClaimTraceReader,SQLiteTraceStore

def read(path):
    return json.loads(path.read_bytes())

def pin(v):
    return sha256(rfc8785.dumps(v)).hexdigest()

def run(out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,test,actual,expected):
        checks.append(dict(case=case,test=test,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    def rejects(label,operation):
        try:operation()
        except ValueError: return True
        raise AssertionError(label)
    manifest=ROOT/"evidence/W12-A12/formal-readback-001/scenario/manifest.json"
    contract=runpy.run_path(str(ROOT/"evidence/W12-A12/independent-build003-001/reconcile.py"))["verified_contract"]
    native=read(manifest)
    for file,expected in native["raw"].items():
        check("T-AC17-P","archived native artifact "+file,sha256((manifest.parent/file).read_bytes()).hexdigest(),expected)
    cases=read(manifest.parent/"cases.json")
    scenarios=read(manifest.parent/"isolation.json")
    for case,records in scenarios.items():
        for intent,item in records["business_contracts"].items():
            contract(intent,item)
            check("T-AC17-P","verified native approval plus three separately keyed draft signatures / "+case+"/"+intent,True,True)
    example=cases["T-AC12-P"]
    action=scenarios["T-AC12-P"]["business_contracts"]["approved-effect"]
    tenant=action["request"]["tenant"]
    target=action["request"]["target"]
    task=action["action"]["task_id"];intent=action["request"]["intent"]
    before=example["before"];after=example["after"]
    receipt,=after["receipts"]
    check("T-AC17-P","read-only PG origin and exact receipt", [after["role"],after["read_only"],receipt[0],receipt[2]],
          ["m11_observe","on",intent,pin(action["request"])])
    check("T-AC17-P","receipt tracks exact before/after and quantity",[before["state"][:2],after["state"][:2]],
          [[0,action["request"]["revision"]],[action["request"]["value"],action["request"]["revision"]+1]])
    source_rows=[("source",target,before["state"][1],before["role"],before),
                 ("source",target,after["state"][1],after["role"],after),
                 ("policy",intent,1,action["native_approval"]["body"]["signer"],action["native_approval"]),
                 ("tool",intent,1,after["role"],receipt)]
    versions={}
    refs=[]
    for kind,key,revision,producer,body in source_rows:
        versions[(tenant,kind,key,revision)]=dict(producer=producer,body=body)
        refs.append(dict(tenant=tenant,kind=kind,id=key,revision=revision,producer=producer,sha256=pin(body)))
    original=dict(task=task,tenant=tenant,id="readback/quantity",evidence=refs)
    with TemporaryDirectory(prefix="eaief-claim-") as tmp,closing(sqlite3.connect(Path(tmp)/"trace.db",isolation_level=None)) as db:
        db.executescript((ROOT/"src/eaief/audit/claim_archive.sql").read_text("utf8"))
        token=secrets.token_urlsafe(24)
        token_pin=sha256(token.encode()).hexdigest()
        def save(claim):
            db.execute("INSERT OR REPLACE INTO claim VALUES(?,?,?,?)",(tenant,task,original["id"],rfc8785.dumps(claim)))
        save(original)
        db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,unixepoch()+300)",(tenant,task,original["id"],token_pin))
        for key,record in versions.items():
            db.execute("INSERT INTO origin VALUES(?,?,?,?,?,?)",(*key,record["producer"],rfc8785.dumps(record["body"])))
            db.execute("INSERT INTO origin_grant VALUES(?,?,?,?,?,unixepoch()+300)",(*key,token_pin))
        reader=ClaimTraceReader(SQLiteTraceStore(Path(tmp)/"trace.db",token))
        def lookup():return reader.read(task,original["id"])
        result=lookup()
        check("T-AC17-P","ungranted read discloses no evidence",ClaimTraceReader(SQLiteTraceStore(Path(tmp)/"trace.db","no-grant")).read(task,original["id"]),dict(state="unknown"))
        check("T-AC17-P","versioned native origins accessible",result["origins"],refs)
        check("T-AC17-P","unavailable internal messages explicit",result["internal_model_messages"],None)
        for i,(field,change) in enumerate([("sha256","0"*64),("producer",""),("id","absent")]):
            changed=deepcopy(original)
            changed["evidence"][0][field]=change
            save(changed)
            if field=="id":actual=lookup()
            else:actual=rejects(field,lookup)
            check("T-AC17-N","incomplete or inconsistent "+field,actual,dict(state="unknown") if field=="id" else True)
        changed=deepcopy(original);changed["evidence"].pop();save(changed)
        check("T-AC17-N","missing tool receipt",rejects("missing tool",lookup),True)
        save(dict(original,internal_model_tokens=341))
        check("T-AC17-N","unobserved internal count stays unknown",lookup()["internal_model_tokens"],None)
        changed=deepcopy(original);changed["evidence"][0]["revision"]=after["state"][1];save(changed)
        check("T-AC17-R","different native revision cannot satisfy old read",rejects("wrong revision",lookup),True)
        save(original)
        policy=(tenant,"policy",intent,1)
        db.execute("UPDATE origin_grant SET expires=0 WHERE (tenant,kind,id,revision)=(?,?,?,?)",policy)
        check("T-AC17-R","scope omits one origin and reveals no partial graph",lookup(),dict(state="unknown"))
        db.execute("UPDATE origin_grant SET expires=unixepoch()+300 WHERE (tenant,kind,id,revision)=(?,?,?,?)",policy)
        check("T-AC17-R","original authorized version precise after re-open",lookup(),result)
    for name,document in (("trace",result),("checks",checks)):
        with (out/(name+".json")).open("x",encoding="utf8") as f:json.dump(document,f,ensure_ascii=False,indent=2)
    print(len(checks),"verified trace assertions")

if __name__=="__main__":run(Path(sys.argv[1]).resolve())
