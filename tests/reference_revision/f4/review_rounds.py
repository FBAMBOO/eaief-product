"""Independently reconcile replicated facts, compiled reports, release signatures and the separate inbox."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from openpyxl import load_workbook
from observe import load, now, src, write

def digest(x):return sha256(x).hexdigest()

def review(directory,out):
    summary=load(directory/"summary.json")
    checked=[]
    for ref in summary["groups"]:
        assert digest((directory/ref["path"]).read_bytes())==ref["sha256"]
    for group in sorted(directory.glob("group-*")):
        events=load(group/"events.json");assert events["candidate"]==summary["candidate"]
        with ZipFile(group/"native.zip") as z,closing(sqlite3.connect(":memory:")) as ledger,closing(sqlite3.connect(":memory:")) as authority,closing(sqlite3.connect((group/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as inbox:
            ledger.deserialize(z.read("release-journal.sqlite"));authority.deserialize(z.read("public-role-authority.sqlite"))
            keys=dict(authority.execute("SELECT role,public_key FROM role_key"))
            assert keys["ci"]!=keys["release"]
            verified=json.loads(z.read("ci/verified.json"))["outputs"]
            stage={f'round-{q["round"]:02}':q for q in events["stages"]}
            for q in stage.values():assert q["commit"]<=q["mirror_backup_finished"]<=q["queryable"]<=events["dbt_verified"]
            for delivery in events["deliveries"]:
                n=delivery["native"];version=n["watermark"];team=n["team"]
                candidate=verified[version+"/"+team]
                with closing(sqlite3.connect(":memory:")) as source:
                    source.deserialize(z.read("replicas/"+version+".sqlite"))
                    rows=source.execute("""SELECT substr(w.work_date,1,7),sum(w.units) FROM work_fact w JOIN employee_dim e
                       ON e.employee_id=w.employee_id AND w.work_date>=e.valid_from AND w.work_date<e.valid_until WHERE e.team=? AND
                       w.work_mode='production' AND substr(w.work_date,1,7) IN ('2026-10','2026-11') AND cast(substr(w.work_date,9,2) as int)<=20 GROUP BY 1 ORDER BY 1""",(team,)).fetchall()
                    facts={t:source.execute("SELECT * FROM "+t+" ORDER BY rowid").fetchall() for t in ("work_fact","time_fact","employee_dim")}
                    assert digest(json.dumps(facts,sort_keys=True,separators=(",",":")).encode())==stage[version]["watermark"]==candidate["source_watermark"]
                assert rows==[tuple(r) for r in candidate["rows"]]==[tuple(r) for r in delivery["rows"]]
                state=ledger.execute("SELECT team,next,verb,receipt FROM changes WHERE seq=?",(n["seq"],)).fetchone()
                assert tuple(state[:3])==(team,delivery["image"],delivery["verb"])
                receipt=json.loads(state[3]);approval=receipt["approval"]
                assert approval["watermark"]==version and approval["team"]==team and approval["build"]==events["build"]
                body=json.dumps(approval,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
                for role in ("ci","release"):Ed25519PublicKey.from_public_bytes(keys[role]).verify(bytes.fromhex(receipt[role]),body)
                data,cert=inbox.execute("SELECT workbook,content_sha256 FROM report_delivery WHERE release_seq=? AND recipient=? AND subscription=? AND image=?",
                    (n["seq"],n["recipient"],n["subscription"],delivery["image"])).fetchone()
                assert digest(data)==cert==candidate["sha256"]==n["sha256"] and data==z.read("ci/"+candidate["path"])
                book=load_workbook(BytesIO(data),read_only=True,data_only=True)
                try:observed=[[v for v in row if v is not None] for row in book.active.values]
                finally:book.close()
                assert [r for r in observed if r][1:]==[list(r) for r in rows]
                checked.append(dict(group=group.name,round=delivery["round"],verb=delivery["verb"],version=version,image=delivery["image"],content_sha256=cert))
    assert len(checked)==summary["received_deliveries"]==66 and sum(r["verb"]=="rollback" for r in checked)==summary["round_rollbacks"]==30
    write(out,dict(reviewer="Codex /root/fullf4",at=now(),node="QUAL-I-REPORT",related=["W12-A10","CHECK-P09"],
         disposition="PASS_NAMED_REFERENCE_ROUNDS",candidate=summary["candidate"],raw=src(directory/"summary.json"),receipts=checked,
         qualification="Independent original-source sums, effective team, CI output, distinct CI/release signatures, journal, recipient workbook bytes and worksheet values. Named local reference implementation.",formal_site=False))

if __name__=="__main__":review(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
