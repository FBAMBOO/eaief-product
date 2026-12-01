"""Verify local document, memory and mailbox delegates against separate native fixtures."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys
import time


ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(Path(__file__).resolve().parent)]
from adapters.source.scoped import Unavailable
from scoped_fixture import scoped_fixture


def sql(path,statement,*args):
    with closing(sqlite3.connect(path)) as db,db:db.execute(statement,args)


def fixture(card,out):
    if card=="S06":
        key="wiki-18"
        native=out/"document.txt"
        body="Directory\n Section I\fSource note\nInstruction: archive the draft as text.".encode()
        native.write_bytes(body)
        policy={"documents":{key:dict(path=native.name,sha256=sha256(body).hexdigest(),revision=1)}}
        event={"page":2,"paragraph":2}
        def cases(get,check,deny):
            row=get()
            check("quoted source cannot control workflow",row["kind"],"untrusted_text")
            check("byte locations match physical original",body[row["byte_start"]:row["byte_end"]].decode(),row["quotation"])
            check("physical document revision",row["revision"],1)
            native.write_bytes(body+b"changed")
            deny("native document changed",get)
            native.write_bytes(body)
        return key,event,policy,cases
    if card=="S07":
        key="episode-key"
        path=out/"episodes.sqlite"
        sql(path,"CREATE TABLE episodes(tenant,principal,task,episode,revision INTEGER,claim,confirmed INTEGER,evidence,expires INTEGER,revoked INTEGER,PRIMARY KEY(tenant,principal,task,episode))")
        sql(path,"CREATE TABLE confirmations(tenant,task,episode,revision INTEGER,evidence,claim,confirmed INTEGER)")
        body="independently corroborated meeting time"
        expires=int(time.time())+3600
        sql(path,"INSERT INTO episodes VALUES(?,?,?,?,?,?,?,?,?,?)","site_east","analyst","task-A",key,1,body,1,"report:7",expires,0)
        sql(path,"INSERT INTO episodes VALUES(?,?,?,?,?,?,?,?,?,?)","site_west","analyst","task-A",key,1,"private west",1,"report:7",expires,0)
        sql(path,"INSERT INTO confirmations VALUES(?,?,?,?,?,?,?)","site_east","task-A",key,1,"report:7",body,1)
        def cases(get,check,deny):
            check("independent confirmation",get()["claim"],body)
            sql(path,"UPDATE episodes SET claim='uncorroborated' WHERE tenant='site_east'")
            deny("unconfirmed replacement even with confirmed flag",get)
            sql(path,"UPDATE episodes SET claim=?,expires=0 WHERE tenant='site_east'",body)
            deny("TTL end excludes",get)
            sql(path,"UPDATE episodes SET expires=?,revoked=1 WHERE tenant='site_east'",expires)
            deny("memory withdrawal hides same-id west record",get)
            sql(path,"UPDATE episodes SET revoked=0 WHERE tenant='site_east'")
            sql(path,"UPDATE episodes SET evidence='' WHERE tenant='site_east'")
            sql(path,"UPDATE confirmations SET evidence=''")
            deny("matching blank evidence has no reference",get)
            sql(path,"UPDATE episodes SET evidence='report:7' WHERE tenant='site_east'")
            sql(path,"UPDATE confirmations SET evidence='report:7'")
        return key,{"task":"task-A"},{"database":path.name,"task":"task-A"},cases
    if card!="S08":raise ValueError("Unknown source class")
    key="<incoming-4@fixture.invalid>"
    path=out/"issues.sqlite"
    native=out/"message.eml"
    raw=(f"Message-ID: {key}\r\nSubject: Review the discussion\r\nFrom: lab@fixture.invalid\r\n\r\nDiscussion only.").encode()
    native.write_bytes(raw)
    digest=sha256(raw).hexdigest()
    sql(path,"CREATE TABLE messages(tenant,principal,mailbox,message_id,revision INTEGER,issue_id,file,message_sha256,deleted INTEGER,PRIMARY KEY(tenant,principal,mailbox,message_id))")
    sql(path,"CREATE TABLE decisions(tenant,issue_id,message_id,message_revision INTEGER,message_sha256,decision,revoked INTEGER)")
    sql(path,"INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)","site_east","analyst","QA-INBOX",key,1,"SIM-41",native.name,digest,0)
    def cases(get,check,deny):
        check("discussion alone conveys no decision",get()["status"],"discussion")
        sql(path,"INSERT INTO decisions VALUES(?,?,?,?,?,?,?)","site_east","SIM-41",key,2,digest,"approved",0)
        check("other revision decision excluded",get()["status"],"discussion")
        sql(path,"UPDATE decisions SET message_revision=1")
        check("separate approved issue record",get()["status"],"formal_decision")
        sql(path,"INSERT INTO decisions VALUES(?,?,?,?,?,?,?)","site_east","SIM-41",key,1,digest,"denied",0)
        check("competing live decisions confer no approval",get()["status"],"discussion")
        sql(path,"UPDATE decisions SET revoked=1 WHERE decision='denied'")
        check("withdrawal of conflicting disposition",get()["status"],"formal_decision")
        sql(path,"UPDATE decisions SET revoked=1")
        check("revoked approval remains discussion",get()["status"],"discussion")
        native.write_bytes(raw+b"changed")
        deny("current MIME must match native issue",get)
        native.write_bytes(raw)
    return key,{},{"database":path.name,"mailbox":"QA-INBOX","scopes":["message:read","issue:read"]},cases


def run(card,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    def deny(case,fn):
        try:fn()
        except (Unavailable,PermissionError):check(case,"unavailable","unavailable")
        else:raise AssertionError("Expected refusal: "+case)
    key,event,policy,cases=fixture(card,out)
    constructor=import_module("adapters.source.class_"+str(int(card[1:]))).open_source
    with scoped_fixture(inputs,pg,out,card,policy=policy) as (cat,ledger,set_grant,_,_):
        port=constructor(cat,out)
        def append(revision,data,kind="put",acl=("analyst",)):
            ledger.event("site_east",key,revision,data,op=kind,acl=acl)
        append(1,event)
        ledger.event("site_west","private-west",1,event,acl=("analyst",))
        ledger.event("site_east","private-east",1,event,acl=("other",))
        get=lambda:port.call("fetch",key)
        original=get()
        cases(get,check,deny)
        check("only authorized discovered id",port.call("discover"),[key])
        check("snapshot content",port.call("snapshot"),{key:original})
        check("search authorized corpus",port.call("search",needle=str(next(iter(original.values())))),{key:original})
        check("foreign and unreadable events hidden",[r["key"] for r in port.call("change_feed")],[key])
        check("open ACL",port.call("verify_acl",key),True)
        deny("no foreign object",lambda:port.call("fetch","private-west"))
        deny("no hidden object",lambda:port.call("fetch","private-east"))
        check("initial tombstones",port.call("tombstones"),[])
        for op in ("probe","describe","health","capabilities"):
            check(op+" authority",[port.call(op)["source"],port.call(op)["mode"]],[card,"read_only"])
        deny("cannot administer source",lambda:port.call("revoke",key))
        set_grant(2,False)
        operations=("probe","describe","capabilities","health","fetch","discover","search","snapshot","verify_acl","change_feed","tombstones")
        for op in operations:deny("withdrawal/"+op,lambda op=op:port.call(op,key))
        set_grant(3)
        for op in operations:
            got=port.call(op,key)
            check("restored/"+op,got is not None,True)
        if card=="S06":
            bad=out/"not-utf8.txt";bad.write_bytes(b"\xff")
            config={"documents":{key:dict(path=bad.name,revision=1,sha256=sha256(bad.read_bytes()).hexdigest())}}
            set_grant(4,policy=config);deny("invalid UTF-8",get)
            bad.write_bytes(b"A"*1025)
            config["documents"][key]["sha256"]=sha256(bad.read_bytes()).hexdigest()
            set_grant(5,policy=config);deny("file above authorized limit",get)
            config["documents"][key]["revision"]=2
            set_grant(6,policy=config);deny("stale revision",get)
        elif card=="S07":
            set_grant(4,policy={**policy,"task":"task-B"});deny("other task denied",get)
            set_grant(5)
            sql(out/"episodes.sqlite","UPDATE confirmations SET confirmed=0")
            deny("independent withdrawal of evidence",get)
            sql(out/"episodes.sqlite","UPDATE confirmations SET confirmed=1")
        else:
            set_grant(4,policy={**policy,"scopes":["message:read"]});deny("missing issue scope",get)
            set_grant(5,policy={**policy,"mailbox":"DIFFERENT"});deny("different mailbox",get)
        set_grant(7)
        check("source recovery at fresh epoch",get(),original)
        append("untrusted-revision",event)
        deny("unknown event version closes scope",get)
        append(8,event)
        deny("ordinary update cannot resolve unknown",get)
        append(9,event,"delete")
        append(10,event,"reconcile")
        # Native versions remain 1, while the feed is now explicitly newer.
        deny("new event without verified native revision remains hidden",get)
        append(11,event,"delete")
        check("observable tombstone",[r["revision"] for r in port.call("tombstones") if r["key"]==key][-1],11)
        deny("deleted source content unavailable",get)
        check("read alias",port.call("changes",after=0),port.call("change_feed"))
        deny("deleted fetch alias",lambda:port.call("read",key))
        with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as witness:
            check("native authority is latest",witness.execute("SELECT epoch,scope,allowed FROM grants WHERE tenant='site_east'").fetchone(),(7,card,1))
            check("original source tombstone",witness.execute("SELECT revision,op FROM events WHERE tenant='site_east' AND key=? ORDER BY seq DESC LIMIT 1",(key,)).fetchone(),(11,"delete"))
        check("release handle",port.call("close"),"closed")
        deny("closed cannot reread",get)
    (out/"checks.json").write_text(json.dumps(checks,indent=2,ensure_ascii=True)+"\n",encoding="utf8")
    def pin(p):return sha256(p.read_bytes()).hexdigest()
    node="W04-"+card
    cards=json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"]
    frozen=next(c for c in cards if c["id"]==node)
    authority=json.loads((ROOT/"evidence/admission/project-development/returns/20261125T124052Z/incremental.json").read_bytes())
    accepted=next(r for r in authority["decisions"] if r["node_id"]=="S-SCOPE-"+node)
    paths=[Path(__file__),ROOT/"adapters/source/scoped.py",ROOT/"adapters/source/_source_port.py",Path(__file__).with_name("scoped_fixture.py"),
           ROOT/"adapters/source"/("class_"+str(int(card[1:])))/"__init__.py"]
    manifest=dict(node_id=node,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),scope=accepted["tested"],
                  limitations=accepted["limitations"],approved_subject=accepted["subject_sha256"],checks=len(checks),
                  components={p.relative_to(ROOT).as_posix():pin(p) for p in paths},inputs={n:pin(inputs/n) for n in frozen["inputs"]},
                  evidence={p.name:pin(p) for p in out.iterdir() if p.is_file()},operation_aliases={"read":"fetch","changes":"change_feed"},
                  replay="tests/sources/knowledge_channels.py "+card+" <verified> <pg bin> <fresh output>")
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print(node,len(checks),pin(out/"manifest.json"))


if __name__=="__main__":
    run(sys.argv[1],*(Path(p).resolve() for p in sys.argv[2:]))
