"""Run the local budget worker with independent source and ledger readers and competing connections."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Barrier


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.budget import BudgetLedger


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    path=out/"ledger.sqlite"
    source=out/"source.sqlite"
    now=[0]
    q=BudgetLedger(path,source,clock=lambda:now[0])
    q.initialize({"steps":3,"tokens":8,"external":1})
    with closing(sqlite3.connect(source)) as db,db:
        db.execute("CREATE TABLE effects(intent TEXT PRIMARY KEY,step TEXT,fence INTEGER)")
    checks=[]
    def test(name,actual,expected):
        checks.append(dict(name=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    def rows(query,*args,database=path):
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
            return db.execute(query,args).fetchall()
    def rev(step):return rows("SELECT revision FROM steps WHERE id=?",step)[0][0]
    def mutate(sql,*args):
        with closing(sqlite3.connect(source)) as db,db:db.execute(sql,args)
    def process_reconcile(key):
        proc=subprocess.run([sys.executable,"-I","-B",__file__,"reconcile",str(path),str(source),key,str(now[0])],
                            capture_output=True,text=True,timeout=15,check=True)
        return json.loads(proc.stdout)
    prompts={s:"Separate prompt bytes / "+s for s in ("first","second","child","human","follow","waiting")}
    (out/"prompts.json").write_text(json.dumps(prompts,indent=2),encoding="utf8")
    for step in ("first","second"):
        p=q.add(step,prompts[step],{"steps":2,"tokens":7,"external":1})
        test("original prompt hash "+step,p,"sha256:"+sha256(prompts[step].encode()).hexdigest())
    q.add("child",prompts["child"],{"steps":1},["first","second"])
    test("dependent not eligible",q.claim("child",rev("child"),"worker-1",9),None)
    test("dependent cannot unblock",q.unblock("child"),False)
    def race(choices):
        ready=Barrier(2)
        def take(item):
            step,machine=item
            r=rev(step)
            ready.wait(5)
            return q.claim(step,r,machine,5)
        with ThreadPoolExecutor(2) as pool:return list(pool.map(take,choices))
    picks=[("first","w1"),("second","w2")]
    result=race(picks)
    test("last unit one winner",result.count(1),1)
    step,worker=picks[result.index(1)]
    other,other_worker=picks[result.index(None)]
    test("reserved units exact",rows("SELECT unit,held FROM accounts ORDER BY unit"),[("external",1),("steps",2),("tokens",7)])
    test("wrong worker denied",q.start_effect(step,other_worker,1,"bad"),False)
    test("wrong fence denied",q.start_effect(step,worker,11,"bad"),False)
    test("no boolean fence",q.start_effect(step,worker,True,"bad"),False)
    test("not expired",q.cancel_or_expire(step),False)
    now[0]=5
    test("expiry visible",q.inspect()["overdue"],[step])
    test("expiry blocks emit",q.start_effect(step,worker,1,"bad"),False)
    test("expire and release",q.cancel_or_expire(step),"blocked")
    test("reservations cleared",rows("SELECT count(*) FROM reservations"),[(0,)])
    test("recompute dependency",q.unblock(step),True)
    expected=rev(step)
    result=race([(step,"r1"),(step,"r2")])
    test("one claimant per revision",result.count(2),1)
    holder=["r1","r2"][result.index(2)]
    test("old revision denied",q.claim(step,expected,holder,2),None)
    test("old worker fenced",q.start_effect(step,worker,1,"old"),False)
    test("start intent",q.start_effect(step,holder,2,"marker-one"),True)
    test("no second start",q.start_effect(step,holder,2,"changed-intent"),False)
    test("boolean cancel required",q.cancel_or_expire(step,cancel=1),False)
    test("cancel retained in flight",q.cancel_or_expire(step,cancel=True),"reconciling")
    test("new interpreter empty receipt unresolved",process_reconcile(step),"reconciling")
    test("pending still holds all units",len(q.inspect()["reservations"]),3)
    mutate("INSERT INTO effects VALUES(?,?,?)","marker-one",step,1)
    test("wrong source fence unresolved",process_reconcile(step),"reconciling")
    mutate("UPDATE effects SET step=?,fence=2",other)
    test("wrong source step unresolved",q.reconcile(step),"reconciling")
    mutate("ALTER TABLE effects RENAME TO offline_effects")
    test("missing source stays unresolved",q.reconcile(step),"reconciling")
    mutate("ALTER TABLE offline_effects RENAME TO effects")
    mutate("UPDATE effects SET step=?",step)
    test("committed source resolves after process restart",process_reconcile(step),"completed")
    test("repeat resolves only once",process_reconcile(step),"completed")
    test("source effect counted once",rows("SELECT count(*) FROM effects",database=source),[(1,)])
    test("no double charge",rows("SELECT unit,held,spent FROM accounts ORDER BY unit"),[("external",0,1),("steps",0,2),("tokens",0,7)])
    test("cancel and intent preserved",rows("SELECT cancel,intent,state FROM steps WHERE id=?",step),[(1,"marker-one","completed")])
    test("cancel trace",rows("SELECT phase FROM cancel_requests WHERE step=?",step),[("reconciling",)])
    test("budget exhausted",q.claim(other,rev(other),other_worker,3),None)
    test("cancel without submission",q.cancel_or_expire(other,cancel=True),"cancelled")
    test("cancelled prerequisite blocks child",q.unblock("child"),False)
    q.add("follow",prompts["follow"],{"steps":1},[step])
    test("source-confirmed dependency starts",q.unblock("follow"),True)
    p=q.add("human",prompts["human"],{"tokens":1},actor="designated")
    test("boolean version rejected",q.pause("human",True,"question",30),False)
    test("expired human wait rejected",q.pause("human",rev("human"),"question",4),False)
    test("enter bounded wait",q.pause("human",rev("human"),"question",30),True)
    r=rev("human")
    for label,values in (("old version",(r-1,p,"question","designated")),("other prompt",(r,"sha256:other","question","designated")),
                         ("other question",(r,p,"new","designated")),("other actor",(r,p,"question","other")),("bool version",(True,p,"question","designated"))):
        test(label,q.answer("human",*values),False)
    now[0]=15
    test("checkpoint age",next(x for x in q.inspect()["steps"] if x["id"]=="human")["checkpoint_age"],10)
    test("wait persists when reopening",BudgetLedger(path,source,clock=lambda:15).answer("human",r,p,"question","designated"),True)
    test("used answer not reusable",q.answer("human",r,p,"question","designated"),False)
    q.add("waiting",prompts["waiting"],{"steps":1})
    q.pause("waiting",rev("waiting"),"ends",16)
    now[0]=16
    test("expiry boundary",q.answer("waiting",rev("waiting"),"sha256:"+sha256(prompts["waiting"].encode()).hexdigest(),"ends","fixture-owner"),False)
    try:BudgetLedger(path,out/"other.sqlite").reconcile(step)
    except ValueError: test("cannot swap receipt origin",True,True)
    else:raise AssertionError("receipt source swapped")
    test("all units reconciled",rows("SELECT unit FROM accounts a WHERE held<0 OR spent<0 OR held+spent>capacity OR "
          "held!=COALESCE((SELECT sum(amount) FROM reservations r WHERE r.unit=a.unit),0)"),[])
    test("each revision has one outbox record",rows("SELECT id FROM steps s WHERE s.revision!=(SELECT count(*) FROM events WHERE step=s.id)"),[])
    test("terminal event accounting",rows("SELECT state FROM events WHERE step=? ORDER BY revision DESC LIMIT 2",step),[("completed",),("validating",)])
    test("no duplicate resource effects",rows("SELECT count(*) FROM effects",database=source),[(1,)])
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    (out/"inspection.json").write_text(json.dumps(q.inspect(),indent=2),encoding="utf8")
    def pin(p):return sha256(p.read_bytes()).hexdigest()
    card=next(c for c in json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"]=="W03-T02")
    src=[ROOT/"src/eaief/budget/__init__.py",ROOT/"src/eaief/budget/schema.sql",Path(__file__)]
    m=dict(node_id="W03-T02",producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
           source={p.relative_to(ROOT).as_posix():pin(p) for p in src},inputs={p:pin(inputs/p) for p in card["inputs"]},
           approved_scope_subject="01d764540d679fa5c1219fb51abf52a319203b9788ce5c8d41d169433ac5a4a8",
           evidence={p.name:pin(p) for p in out.iterdir()},checks=len(checks),
           scope="Single tenant-specific local ledger, three integer fixture units and a distinct fixed read-only SQLite receipt origin. No shared enterprise capacity or hosted workflow deployment.",
           replay="tests/workflow/budget_ledger.py <verified inputs> <fresh directory>")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n",encoding="utf8")
    print(len(checks),pin(out/"manifest.json"))


if __name__=="__main__":
    if sys.argv[1]=="reconcile":
        _,_,ledger,source,step,now=sys.argv
        print(json.dumps(BudgetLedger(ledger,source,clock=lambda:int(now)).reconcile(step)))
    else:
        run(*(Path(p).resolve() for p in sys.argv[1:]))
