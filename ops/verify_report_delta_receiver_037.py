"""Independently reconcile source facts, signed workbooks and each physical Delta log version."""
from contextlib import ExitStack, closing
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pyarrow.parquet as parquet
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from verify_system_observed import finish
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/node-work/report-delta"
SELF=Path(__file__).resolve()
SQL="""SELECT substr(w.work_date,1,7),sum(w.units)
 FROM work_fact w JOIN employee_dim e ON e.employee_id=w.employee_id
 AND e.valid_from<=w.work_date AND w.work_date<e.valid_until
 WHERE e.team=? AND w.work_mode='production' AND EXISTS
 (SELECT 1 FROM time_fact t WHERE t.employee_id=w.employee_id AND t.work_date=w.work_date AND t.work_mode='production')
 GROUP BY 1 ORDER BY 1"""


def source_rows(archive,label,team):
    with closing(sqlite3.connect(":memory:")) as data:
        data.deserialize(archive.read("replicas/"+label+".sqlite"))
        rows={name:data.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall()
              for name in ("work_fact","time_fact","employee_dim")}
        watermark=sha256(json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        return watermark,data.execute(SQL,(team,)).fetchall()


def sheet_rows(workbook):
    with ZipFile(BytesIO(workbook)) as book:
        sheet=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows=[]
    for row in sheet.findall(".//{*}sheetData/{*}row"):
        if int(row.get("r"))<4:
            continue
        cells={c.get("r")[0]:c for c in row.findall("{*}c")}
        if cells:
            rows.append((cells["B"].findtext(".//{*}t"),int(cells["C"].findtext("{*}v"))))
    return rows


def inspect_group(group,table,observations):
    events=read(group/"events.json")["deliveries"]
    logs=sorted((table/"_delta_log").glob("[0-9]"*20+".json"))
    assert len(events)==len(logs)==11 and len(observations)==12
    rows=[]
    active=set()
    with ExitStack() as ctx:
        arc=ctx.enter_context(ZipFile(group/"native.zip"))
        journal,role=[ctx.enter_context(closing(sqlite3.connect(":memory:"))) for _ in range(2)]
        inbox=ctx.enter_context(closing(sqlite3.connect((group/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)))
        journal.deserialize(arc.read("release-journal.sqlite"))
        role.deserialize(arc.read("public-role-authority.sqlite"))
        for seq,(log,event,observed) in enumerate(zip(logs,events,observations,strict=False),1):
            assert int(log.stem)==seq-1 and observed["seq"]==seq and observed["group"]==group.name
            actions=[json.loads(line) for line in log.read_bytes().splitlines()]
            [commit]=[line["commitInfo"] for line in actions if "commitInfo" in line]
            active.difference_update(line["remove"]["path"] for line in actions if "remove" in line)
            active.update(line["add"]["path"] for line in actions if "add" in line)
            assert len(active)==1 and commit["group"]==group.name and commit["release_seq"]==str(seq)
            if seq==1:
                baseline_file=set(active)
            [tenant,team,prior,image,verb,raw_auth]=journal.execute("SELECT tenant,team,prior,next,verb,receipt FROM changes WHERE seq=?",(seq,)).fetchone()
            assert (commit["tenant"],commit["team"],commit["image"],commit["verb"])==(tenant,team,image,verb)
            assert commit["authorization_sha256"]==sha256(raw_auth).hexdigest()
            assert commit["operation"]==("RESTORE" if verb=="rollback" else "WRITE")
            if verb=="rollback":
                assert active==baseline_file and commit["operationParameters"]["version"]=="0"
            elif seq>1:
                assert active.isdisjoint(baseline_file)
            auth=json.loads(raw_auth)
            request=auth["approval"]
            label=request["watermark"]
            assert (request["previous"],request["verb"],request["team"],request["tenant"])==(prior,verb,team,tenant)
            assert request["start"]<=datetime.fromisoformat(event["published"]).timestamp()<=request["end"]
            for authority in ("ci","release"):
                [(key,)]=role.execute("SELECT public_key FROM role_key WHERE tenant=? AND role=?",(tenant,authority))
                Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(auth[authority]),rfc8785.dumps(request))
            [(binding,content)]=journal.execute("SELECT binding,content FROM image WHERE id=?",(image,))
            assert sha256(binding).hexdigest()==image
            assert inbox.execute("SELECT team,recipient,image,version,content_sha256,workbook FROM report_delivery WHERE release_seq=?",
                                 (seq,)).fetchall()==[(team,commit["recipient"],image,label,sha256(content).hexdigest(),content)]
            watermark,expected=source_rows(arc,label,team)
            assert json.loads(binding)["output"]["source_watermark"]==watermark and sheet_rows(content)==expected
            item=table/next(iter(active))
            assert item.parent==table and commit["release_version"]==label
            physical=parquet.read_table(item).to_pylist()
            assert sorted((r["month"],r["units"]) for r in physical)==expected and len(expected)==2
            assert all((r["source_watermark"],r["team"],r["workbook_sha256"])==
                       (watermark,team,sha256(content).hexdigest()) for r in physical)
            assert observed["observed"]==sorted(physical,key=lambda r:r["month"])
            assert observed["history"]["txnId"]==commit["txnId"] and observed["version"]==seq-1
            rows.append(dict(group=group.name,sequence=seq,version=seq-1,verb=verb,label=label,watermark=watermark,
                             values=expected,transaction=ref(log),parquet=ref(item),image=image,
                             authorization_sha256=commit["authorization_sha256"]))
    status=observations[-1]
    assert (status["old_retry_seq"],status["old_retry_version"],status["unregistered"],status["unchanged_version"])==(2,1,12,10)
    return rows


def verify():
    end=ref(AREA/"receiver/end.json")
    execution=read(checked(end))
    reg=execution["registration"]
    plan=read(checked(reg))
    first=read(checked(plan["initial"]))
    publication=read(checked(first["publisher"]))
    assert publication["candidate"]==plan["candidate"]==execution["candidate"]
    raw=[first["publisher"],*publication["raw"],execution["observations"],execution["authorized"],*execution["physical_files"]]
    for pin in raw:
        checked(pin)
    obs=read(checked(execution["observations"]))
    series=[]
    for group in sorted((AREA/"publisher/native").glob("group-*")):
        series.extend(inspect_group(group,AREA/"receiver/tables"/group.name,[r for r in obs if r["group"]==group.name]))
    changes=[r["watermark"] for r in series if r["verb"]=="deploy" and r["sequence"]>1]
    restores=[r for r in series if r["verb"]=="rollback"]
    assert len(series)==66 and len(set(changes))==len(changes)==len(restores)==30
    result=immutable(AREA/"independent-review.json",dict(program=ref(SELF),candidate=plan["candidate"],
        registration=reg,execution=end,groups=6,watermark_changes=30,physical_restores=30,
        signed_images_received=66,verified_key_values=132,immediate_replays=66,late_replays=6,
        unregistered_sequences_with_no_write=6,key_differences=0,versions=series))
    return finish("report-delta-037",SELF,reg,end,[("W08-T03","PARTIAL",
        "Native local Delta Lake commit log and Parquet independently match signed dbt/RDL subscription deliveries and source facts across 30 watermarks and 30 physical restores. Hosted Warehouse, OneLake and SSRS are still unobserved.",result)],
        plan["dataset"],[result,*raw],execution["started_at"],execution["ended_at"],[end],
        "Six isolated synthetic pipelines, local real dbt, ReportViewer, SQLite, Git, native Delta transaction log and Parquet; offline.")


if __name__=="__main__":
    print(verify())
