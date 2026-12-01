"""Compare the subscriber's actual received workbooks with the independently approved report releases."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import time
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
TEMP=Path(gettempdir())


def pin(raw):
    return sha256(raw).hexdigest()


def receive(inbox):
    with closing(sqlite3.connect(inbox.as_uri()+"?mode=ro",uri=True)) as db:
        deliveries=db.execute("SELECT subscription,release_seq,team,recipient,version,image,content_sha256,workbook "
                              "FROM report_delivery ORDER BY subscription,release_seq").fetchall()
    rows=[]
    for subscription,seq,team,to,version,image,digest,body in deliveries:
        assert pin(body)==digest
        with ZipFile(BytesIO(body)) as archive:
            sheet=archive.read("xl/worksheets/sheet1.xml")
            assert archive.testzip() is None
        rows.append(dict(subscription=subscription,seq=seq,team=team,recipient=to,watermark=version,
                         image=image,sha256=digest,worksheet_sha256=pin(sheet),bytes=len(body)))
    return rows


def run(out,validator):
    sys.path.insert(0,str(ROOT/"tests/engineering"))
    from reports import run as exercise
    out.mkdir(parents=True,exist_ok=False)
    inbox=(out/"recipient.sqlite").resolve()
    with closing(sqlite3.connect(inbox)) as db,db:
        db.executescript((ROOT/"adapters/engineering/subscription.sql").read_text())
        db.execute("INSERT INTO inbox_identity VALUES('report-office')")
    findings=[]
    def watch(port,ref,watermark,stage):
        def call(id="weekly",team="A"):
            return port.deliver_subscription(ref,team,watermark,id)
        def deny(id,team="A"):
            try:call(id,team)
            except PermissionError as exc:return str(exc)
            raise AssertionError("Subscription outside its grant: "+id)
        def read_from_receiver():
            return json.loads(subprocess.check_output([sys.executable,"-I","-B",__file__,"--receive",str(inbox)]))
        if stage=="initial":
            t=int(time())
            with closing(sqlite3.connect(port.authority)) as db,db:
                for id,recipient,start,end,budget in [("weekly","report-office",t-15,t+900,3),
                            ("once","report-office",t-15,t+900,1),("expired","report-office",t-30,t-5,1),
                            ("incorrect-recipient","another-office",t-15,t+900,1)]:
                    db.execute("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",
                               (ref["tenant"],"analyst","A",id,recipient,str(inbox),start,end,budget))
            denied={id:deny(id) for id in ["unregistered","expired","incorrect-recipient"]}
            denied["other team"]=deny("weekly","B")
            assert read_from_receiver()==[]
            assert call("once")==call("once")
        else:
            denied={"one-delivery ceiling":deny("once")}
        original=port.readback(ref,"A",watermark)
        first=call()
        assert call()==first
        observed=read_from_receiver()
        current=next(r for r in observed if r["subscription"]=="weekly" and r["seq"]==first["release_seq"])
        assert current["sha256"]==pin(original)==first["sha256"] and current["watermark"]==watermark
        if stage=="rollback":
            with closing(sqlite3.connect(port.authority)) as db,db:
                db.execute("DELETE FROM report_subscription WHERE subscription='weekly'")
            denied["after withdrawal"]=deny("weekly")
            assert read_from_receiver()==observed
        findings.append(dict(stage=stage,read_at=datetime.now(timezone.utc).isoformat(),sent=first,
                             receiver=current,recipient_rows=len(observed),denied=denied))
    with TemporaryDirectory(prefix="eaief-sub-",ignore_cleanup_errors=True) as work:
        path=Path(work).resolve()/"native"
        exercise(ROOT/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",TEMP/"e3q11c/dbt/python.exe",
                 validator,TEMP/"eaief_e2_reportviewer_packages",TEMP/"eaief-e3-rdl-schema-1125",path,observe_release=watch)
        tracked=json.loads((path/"activation-readback.json").read_bytes())
        with closing(sqlite3.connect(path/"reports/releases.sqlite")) as conn:
            sent=conn.execute("SELECT tenant,subscription,release_seq,recipient,image,sha256 FROM sent_subscription ORDER BY 2,3").fetchall()
        raw_checks=(path/"manifest.json").read_bytes()
    assert [f["recipient_rows"] for f in findings]==[2,3,4]
    assert findings[0]["sent"]["image"]==findings[2]["sent"]["image"]!=findings[1]["sent"]["image"]
    assert len(sent)==4
    pins={name:pin((ROOT/name).read_bytes()) for name in ["adapters/engineering/__init__.py","adapters/engineering/policy.sql",
          "adapters/engineering/subscription.sql","tests/engineering/reports.py","tests/reference_revision/subscriptions.py"]}
    (out/"native-build.json").write_bytes(raw_checks)
    (out/"readback.json").write_text(json.dumps(dict(scope="Actual isolated file subscription with signed native dbt and RDL/ReportViewer workbooks.",
         inputs=pins,release_events=tracked,sender=sent,receiver_database_sha256=pin(inbox.read_bytes()),events=findings,
         vendor_claim="A hosted SSRS service subscription was not tested."),indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    if sys.argv[1]=="--receive":
        print(json.dumps(receive(Path(sys.argv[2]).resolve())))
    else:
        run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
