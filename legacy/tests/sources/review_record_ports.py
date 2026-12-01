"""Independent local source owners supply fresh policy, records and conflicts for each card."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/sources")]
from qualified_records import SCHEMAS,build,prepare,encode
from scoped_fixture import scoped_fixture
from adapters.source.scoped import Unavailable


def run(kind,inputs,pg,replay,out,attempt):
    out.mkdir(parents=True,exist_ok=False)
    p=out/"originals"
    p.mkdir()
    native=p/"governed.sqlite"
    checks=[]
    def check(label,got,want):
        checks.append(dict(case=label,actual=got,expected=want,passed=got==want))
    def write(query,values=()):
        with closing(sqlite3.connect(native)) as db,db:
            db.execute(query,values)
    def get():
        try:return port.call("fetch",key)
        except Unavailable:return None
    write("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
    if kind in SCHEMAS:
        key,opts,_=prepare(kind)
        if SCHEMAS[kind]:
            with closing(sqlite3.connect(native)) as db,db:db.executescript(SCHEMAS[kind])
        with closing(sqlite3.connect(native)) as db,db:body,expected=build(kind,db,p,key,1,"positive")
    elif kind=="S14":
        key="later-slot"
        opts={"scope":"board"}
        body={"ticket":key,"scope":"board"}
        write("CREATE TABLE expert_ticket(tenant,ticket,scope,revision INTEGER,state)")
        write("CREATE TABLE expert_role(tenant,principal,scope,role,expires INTEGER)")
        write("CREATE TABLE expert_answer(tenant,ticket,revision INTEGER,scope,principal,claim,expires INTEGER,approved INTEGER)")
        write("INSERT INTO expert_ticket VALUES('site_east',?,'board',1,'confirmed')",(key,))
        deadline=int(time())+1000
        for actor in ("approver-1","approver-2"):
            write("INSERT INTO expert_role VALUES('site_east',?,'board','approved-expert',?)",(actor,deadline))
            write("INSERT INTO expert_answer VALUES('site_east',?,1,'board',?,'early',?,1)",(key,actor,deadline))
        expected={"ticket":key,"scope":"board","claim":"early","principals":["approver-1","approver-2"],"expires":deadline}
    else:
        key="notice"
        opts={"version":"2026-1","license":"internal-citation","outbound":False,"hosts":["news.fixture.invalid"]}
        doc={"published":"2026-10-23","url":"https://news.fixture.invalid/cohort","version":"2026-1","license":"internal-citation",
             "sections":{"part":"Original II, submitted to the project."}}
        capture=p/"archive.json"
        capture.write_bytes(encode(doc))
        body={k:v for k,v in doc.items() if k!="sections"}
        body.update(capture=capture.name,capture_sha256=sha256(capture.read_bytes()).hexdigest(),available=True,
                    revision=1,document=key,section="part",quotation="original text")
        expected=dict(url=doc["url"],version=doc["version"],section="part",date=doc["published"],
                      quotation="original text",capture_sha256=body["capture_sha256"])
    policy={"record_store":native.name,**opts}
    with scoped_fixture(inputs,pg,p,kind,policy=policy) as (cat,ledger,grant,_,_):
        port=import_module("adapters.source.class_"+str(int(kind[1:]))).open_source(cat,p)
        def seed(rev,data):
            raw=encode(data)
            write("INSERT INTO native_record VALUES('site_east',?,?,'analyst',?)",(key,rev,raw))
            ledger.event("site_east",key,rev,{"native_sha256":sha256(raw).hexdigest()},acl=["analyst"])
        seed(1,body)
        check("independent licensed original positive",get(),expected)
        if kind=="S01":
            write("INSERT INTO customer_measure SELECT * FROM customer_measure WHERE tenant='site_east' AND principal='analyst'")
            check("duplicate native row ambiguous",get(),None)
            write("INSERT INTO customer_measure VALUES('site_east','analyst',?,2,91,1)",(key,))
            seed(2,dict(body,watermark=True))
            check("boolean watermark is no authority for ordinal one",get(),None)
        if kind=="S02":
            grant(2,policy=dict(policy,scopes="assets:read-other"))
            check("malformed scope representation ambiguous",get(),None)
            grant(3,policy=dict(policy,scopes=["assets:read-other"]))
            check("unrelated but similar scope",get(),None)
        if kind=="S03":
            path=p/body["rdl_path"]
            original=path.read_bytes()
            path.write_bytes(original+b" ")
            check("changed file with identical XML meaning",get(),None)
            new=original.replace(b"</Query>",b"</Query><Query><DataSourceName>undeclared</DataSourceName><CommandText>NEW</CommandText></Query>")
            path.write_bytes(new)
            write("INSERT INTO report_source SELECT tenant,principal,source_id,2,definition FROM report_source")
            seed(2,dict(body,rdl_sha256=sha256(new).hexdigest()))
            check("two different Query definitions are ambiguous",get(),None)
        if kind=="S14":
            write("UPDATE expert_answer SET claim='late' WHERE principal='approver-1'")
            check("real distinct independent expert conflict",get(),None)
            write("UPDATE expert_answer SET claim='early' WHERE principal='approver-1'")
            write("UPDATE expert_role SET expires=0 WHERE principal='approver-2'")
            check("second respondent loses authority",get(),None)
            write("UPDATE expert_role SET expires=? WHERE principal='approver-2'",(deadline,))
            check("consensus restored at native source",get(),expected)
        if kind=="S15":
            capture.write_bytes(b"{}")
            check("original document digest drift",get(),None)
            capture.write_bytes(encode(doc))
            grant(2,policy=dict(policy,license="other"))
            check("license withdrawn",get(),None)
            grant(3,policy=dict(policy,hosts="othernews.fixture.invalid"))
            check("malformed host allowlist is no authority to access another publication",get(),None)
        grant(8,False)
        check("withdrawal stops reuse",get(),None)
    subject=ROOT/"evidence"/("W04-"+kind)/attempt/"manifest.json"
    manifest=json.loads(subject.read_bytes())
    pin=lambda path:sha256(path.read_bytes()).hexdigest()
    for field,base in (("components" if "components" in manifest else "sources",ROOT),("inputs",inputs),("evidence",subject.parent)):
        for name,expected in manifest[field].items():
            check(field+":"+name,pin(base/name),expected)
    name="checks.jsonl" if (replay/"checks.jsonl").exists() else "checks.json"
    raw=(replay/name).read_bytes()
    full=[json.loads(line) for line in raw.splitlines()] if name.endswith("jsonl") else json.loads(raw)
    check("full new execution results",sum(r["passed"] for r in full),manifest.get("assertions",manifest.get("checks")))
    shutil.copyfile(replay/name,out/("replay-"+name))
    if (replay/"manifest.json").exists():shutil.copyfile(replay/"manifest.json",out/"replay-manifest.json")
    (out/"holdout.json").write_bytes(encode(checks))
    failed=[r["case"] for r in checks if not r["passed"]]
    record=dict(node_id="W04-"+kind,producer_id=manifest["producer_id"],reviewer_id="Codex /root/platform",
                reviewed_at=datetime.now(timezone.utc).isoformat(),status="REWORK" if failed else "ACCEPTED",
                subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=pin(subject),holdout=len(checks),
                replay=len(full),failures=failed,raw={a.relative_to(out).as_posix():pin(a) for a in sorted(out.rglob("*")) if a.is_file()})
    (out/"review.json").write_bytes(encode(record))
    print(kind,record["status"],failed)


if __name__=="__main__":
    run(sys.argv[1],*(Path(a).resolve() for a in sys.argv[2:6]),sys.argv[6])
