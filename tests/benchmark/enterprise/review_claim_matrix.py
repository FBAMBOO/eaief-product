"""Reconstruct each source and model origin in the aggregate trace and repeat its expiration through the public product reader."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import sqlite3
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"src"))
from eaief.audit.claims import ClaimTraceReader, SQLiteTraceStore

def sha(raw):return sha256(raw).hexdigest()
def canonical_pin(x):return sha(rfc8785.dumps(x))
def must(value,what):
    if not value:raise ValueError(what)

def run(folder,out):
    scope=json.loads((folder/"manifest.json").read_bytes())
    index=ROOT/scope["source_index"]
    must(sha(index.read_bytes())==scope["source_index_sha256"],"source index digest")
    cases={v["id"]:v for v in json.loads(index.read_bytes())["rows"]}
    manifest=json.loads((ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json").read_bytes())
    expected=set(product(cases.keys(),manifest["variants"],manifest["seeds"]))
    origin={}
    files={}
    for key,case in cases.items():
        evidence=[]
        for c in case["sources"]:
            f=ROOT/c["path"]
            if f not in files:
                raw=f.read_bytes()
                files[f]=([json.loads(v) for v in raw.splitlines()] if f.suffix==".jsonl" else json.loads(raw),sha(raw))
            table,h=files[f]
            must(c["sha256"]==h,"source file")
            if isinstance(table,dict):table=table["checks"]
            rows=[{"row":row["row"],"body_sha256":canonical_pin(table[row["row"]-1])} for row in c["observed_rows"]]
            evidence.append(dict(path=c["path"],file_sha256=h,rows=rows))
        dedicated=case.get("dedicated_case")
        if dedicated:
            extracted=sha((ROOT/dedicated["path"]).read_bytes())
            must(extracted==dedicated["sha256"],"dedicated source file")
            evidence.append(dict(path=dedicated["path"],file_sha256=extracted))
        origin["source",key]=evidence
        origin["policy",key]=dict(tenant="EAIEF-SIM",task="T-"+case["ac"],visibility="identified SIM test-observation only",
                                  criterion=key,allowed="read indexed checks",draft_changes_business_state=False)
    paired={}
    for arm,label in [("matrix","initial"),("matrix-concise","revised")]:
        dbpath=folder.parent/arm/"observations.sqlite"
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
            for t,v,s,q,r,o in db.execute("SELECT task,variant,seed,request,response,observation FROM cells WHERE task LIKE 'T-AC-%'"):
                raw=dict(request=sha(q),response=sha(r),receipt=sha(o))
                paired.setdefault((t,v,s),dict(meaning="advisory delivery only"))[label]=raw
    for (t,v,s),body in paired.items():
        must(set(body)=={"initial","revised","meaning"},"missing model arm")
        origin["tool",f"{t}/{v}/{s}"]=body
    obs=folder/"observations.jsonl.gz"
    must(sha(obs.read_bytes())==scope["raw_sha256"],"trace wire integrity")
    with gzip.open(obs,"rt",encoding="utf8") as f:reported=[json.loads(v) for v in f]
    must(Counter((c["case"],c["variant"],c["seed"]) for c in reported)==Counter(expected),"universe")
    token="isolated-review-reader";token_hash=sha(token.encode())
    with TemporaryDirectory(prefix="eaief-trace-matrix-") as tmp:
        path=Path(tmp)/"source.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript((ROOT/"src/eaief/audit/claim_archive.sql").read_text("utf8"))
            for c in reported:
                r=c["readback"];refs=r["origins"];case=c["case"];state=c["ungranted_read"]
                must(r["state"]=="verified" and state=="unknown" and r["internal_model_tokens"] is None and r["internal_model_messages"] is None,"known/unknown boundary")
                must({v["kind"] for v in refs}=={"source","policy","tool"} and len(refs)==3 and r["task"]=="T-"+cases[case]["ac"],"three required correlated origins")
                claim=dict(tenant="EAIEF-SIM",task=r["task"],id=r["id"],evidence=refs)
                db.execute("INSERT INTO claim VALUES(?,?,?,?)",("EAIEF-SIM",r["task"],r["id"],rfc8785.dumps(claim)))
                db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,unixepoch()+300)",("EAIEF-SIM",r["task"],r["id"],token_hash))
                for ref in refs:
                    expected_id=case if ref["kind"]!="tool" else f'{c["task"]}/{c["variant"]}/{c["seed"]}'
                    provider={"source":"observed-case-readback","policy":"synthetic-observation-reader","tool":"two-local-model-receivers"}[ref["kind"]]
                    body=origin[ref["kind"],expected_id]
                    must((ref["tenant"],ref["revision"],ref["producer"],ref["id"],ref["sha256"])==("EAIEF-SIM",1,provider,expected_id,canonical_pin(body)),"native trace origin mismatch")
                    db.execute("INSERT OR IGNORE INTO origin VALUES(?,?,?,?,?,?)",("EAIEF-SIM",ref["kind"],expected_id,1,provider,rfc8785.dumps(body)))
                    db.execute("INSERT OR IGNORE INTO origin_grant VALUES(?,?,?,?,?,unixepoch()+300)",("EAIEF-SIM",ref["kind"],expected_id,1,token_hash))
            db.commit()
            allowed=ClaimTraceReader(SQLiteTraceStore(path,token));guest=ClaimTraceReader(SQLiteTraceStore(path,"no-grant"))
            for c in reported:
                r=c["readback"];identity=r["task"],r["id"]
                must(allowed.read(*identity)==r and guest.read(*identity)=={"state":"unknown"},"independent permitted / guest read")
            db.execute("UPDATE origin_grant SET expires=0 WHERE kind='tool'");db.commit()
            for c in reported:
                r=c["readback"]
                must(allowed.read(r["task"],r["id"])=={"state":"unknown"},"independent expiry")
    summary=dict(frozen_cases=len(cases),one_per_key=len(expected),unique_model_cells=len(paired),authorized_read=len(reported),
                 guest_unknown=len(reported),after_native_grant_expiry_unknown=len(reported),independent_origins=len(origin),
                 scope="Case assertions and model readback bindings, no new execution of source business cases per variant.",
                 reviewed_sha256=scope["raw_sha256"],matrix_sha256=scope["source_index_sha256"])
    with out.open("x",encoding="utf8") as f:json.dump(summary,f,indent=2)
    print(summary)

if __name__=="__main__":run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
