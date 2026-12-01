"""Run the source, approval and execution phases separately for the registered SO-004 fixture."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import QUEUE, RUN, atomic, decode, encoded, read, ref, require

OUT = RUN/"admission/action-004"
DB = OUT/"source.sqlite"
BUILD = RUN/"reference-product-004/EAIEF-REF.zip"
REQUEST = dict(tenant="action-reference",order="SO-004",policy_epoch=1,requester="reference-requester")
FORWARD = dict(REQUEST,to_team="DST",expected_revision=7,intent="action-004-forward")
REVERSE = dict(REQUEST,to_team="SRC",expected_revision=8,intent="action-004-compensate")


def main(step, api):
    if step == "provision":
        require(not DB.exists(),"The named fixture already exists")
        api.install(DB)
        with closing(sqlite3.connect(DB)) as db, db:
            db.executemany("INSERT INTO teams VALUES('action-reference',?,2)",[("SRC",),("DST",)])
            db.execute("INSERT INTO work_orders VALUES('action-reference','SO-004','SRC',7)")
            db.execute("INSERT INTO policy VALUES('action-reference',1)")
        atomic(OUT/"fixture.json",encoded({"candidate":ref(BUILD),"source":DB.relative_to(ROOT).as_posix(),
               "initial":["SO-004","SRC",7],"forward":FORWARD,"compensation":REVERSE,"origin":"SYNTHETIC"}))
        return
    names = ["prepare","approve-forward","execute-forward","approve-compensation","execute-compensation"]
    pos = names.index(step)
    target = OUT/(step+".json")
    require(not target.exists() and (pos==0 or (OUT/(names[pos-1]+".json")).is_file()),"Incorrect trial phase")
    pointer = decode((QUEUE/"current.json").read_bytes())["ledger"]
    receipt = read(pointer)["nodes"]["ENTRY-I-ACTION"]
    require(receipt["state"]=="ACCEPTED" and receipt["subject"]==ref(OUT/"ENTRY-I-ACTION.json"),"No current action permission")
    grant = read(receipt["subject"])["grant"]
    start = datetime.now(timezone.utc)
    require(datetime.fromisoformat(grant["from"])<=start<datetime.fromisoformat(grant["until"]),"Closed window")
    roles = {"prepare":["requester","executor","observer"],"approve-forward":["approver"],
             "execute-forward":["executor","requester","observer"],"approve-compensation":["approver"],
             "execute-compensation":["executor","observer"]}[step]
    tokens = {role:secrets.token_urlsafe(32) for role in roles}
    with closing(sqlite3.connect(DB)) as db, db:
        db.executemany("INSERT INTO principals VALUES(?,?,?,?,1,?)",
                       [(sha256(token.encode()).hexdigest(),REQUEST["tenant"],"reference-"+role,role,
                         datetime.fromisoformat(grant["until"]).timestamp()) for role,token in tokens.items()])
    work = api.WorkOrders(DB)
    result = {}
    if step == "prepare":
        result["before"] = work.outcome(tokens["observer"],FORWARD)
        result["proposal"] = work.prepare(tokens["requester"],FORWARD)
        refused_submit(work,tokens["executor"],FORWARD,result)
    elif step.startswith("approve-") :
        request = FORWARD if step=="approve-forward" else REVERSE
        result["approval"] = work.approve(tokens["approver"],request,min(time()+1800,datetime.fromisoformat(grant["until"]).timestamp()))
        result["request"] = request
    elif step == "execute-forward":
        result["effect"] = work.submit(tokens["executor"],FORWARD)
        result["repeat"] = work.submit(tokens["executor"],FORWARD)
        result["source"] = work.outcome(tokens["observer"],FORWARD)
        result["proposal"] = work.prepare(tokens["requester"],REVERSE)
        refused_submit(work,tokens["executor"],REVERSE,result)
    else:
        result["effect"] = work.submit(tokens["executor"],REVERSE)
        result["source"] = work.outcome(tokens["observer"],REVERSE)
        result["history"] = work.outcome(tokens["observer"],FORWARD)
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        result["state"] = db.execute("SELECT id,team,revision FROM work_orders").fetchall()
        result["effects"] = db.execute("SELECT intent,approver,executor,after_revision FROM effects ORDER BY after_revision").fetchall()
    atomic(target,encoded({"phase":step,"started":start.isoformat(),"finished":datetime.now(timezone.utc).isoformat(),
                          "ledger":pointer,"permission":receipt["receipt"],"result":result}))
    print(step,ref(target)["sha256"])


def refused_submit(work,token,request,result):
    try:
        work.submit(token,request)
    except PermissionError as ex:
        result["without_approval"] = str(ex)
    else:
        raise AssertionError("Transfer succeeded without independent approval")


if __name__=="__main__":
    with TemporaryDirectory(prefix="eaief-ref-action-") as tmp,ZipFile(BUILD) as archive:
        module="adapters/work_orders/__init__.py"
        raw=archive.read(module)
        require(sha256(raw).hexdigest()==json.loads(archive.read("inventory.json"))[module],"Changed adapter")
        file=Path(tmp)/module
        file.parent.mkdir(parents=True)
        file.write_bytes(raw)
        sys.path.insert(0,tmp)
        from adapters import work_orders
        main(sys.argv[1],work_orders)
