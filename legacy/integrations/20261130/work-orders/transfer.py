"""Open a disposable SIM work-order source and exercise the proposal, approval and effect readback."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import argparse
import json
import secrets
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from adapters.work_orders import WorkOrders,install

def provision(path,order="W-100",origin="B",target="A"):
    if not all(isinstance(v,str) and v.strip() for v in (order,origin,target)) or origin==target:
        raise ValueError("Provide an order and two distinct SIM teams")
    install(path)
    keys={r:secrets.token_urlsafe(32) for r in ("requester","approver","executor","observer")}
    with closing(sqlite3.connect(path)) as db,db:
        db.executemany("INSERT INTO teams VALUES(?,?,?)",[("demo",k,2) for k in (origin,target)])
        db.execute("INSERT INTO work_orders VALUES(?,?,?,?)",("demo",order,origin,7))
        db.execute("INSERT INTO policy VALUES('demo',1)")
        db.executemany("INSERT INTO principals VALUES(?,?,?,?,?,?)",[(sha256(t.encode()).hexdigest(),"demo","sim-"+r,r,1,time()+900) for r,t in keys.items()])
    req=dict(tenant="demo",order=order,to_team=target,expected_revision=7,policy_epoch=1,intent=secrets.token_hex(12),requester="sim-requester")
    return WorkOrders(path),keys,req

def demo(order,origin,target):
    with TemporaryDirectory(prefix="eaief-transfer-") as home:
        adapter,users,request=provision(Path(home)/"source.sqlite",order,origin,target)
        before=adapter.outcome(users["observer"],request)
        adapter.prepare(users["requester"],request)
        adapter.approve(users["approver"],request,time()+120)
        receipt=adapter.submit(users["executor"],request)
        repeated=adapter.submit(users["executor"],request)
        return dict(environment="SIM",order=order,before=before,accepted=receipt,repeat=repeated,source=adapter.outcome(users["observer"],request))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--order",default="W-100")
    p.add_argument("--from-team",default="B")
    p.add_argument("--to-team",default="A")
    args=p.parse_args()
    print(json.dumps(demo(args.order,args.from_team,args.to_team),ensure_ascii=False,indent=2))
