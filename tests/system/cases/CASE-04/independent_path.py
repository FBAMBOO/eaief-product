"""Challenge the R3 and typed planning paths without supplying an allocation algorithm to the product."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
sys.path[:0]=[str(x) for x in (HERE,ROOT/"tests/planning",ROOT/"tests/system")]
from run_case import entry
from capability_fixture import planning_fixture
from permit_guard import start, finish


def read(file):
    return json.loads(file.read_bytes())


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def run(inputs,pg,out):
    permit=start("W12-T08")
    target=ROOT/"evidence/W12-T08/attempt-001/manifest.json"
    sealed=read(target)
    checks=[]
    def check(name,actual,wanted):
        checks.append(dict(test=name,observed=actual,expected=wanted,passed=actual==wanted))
        if actual!=wanted:raise AssertionError((name,actual,wanted))
    for name,pin in sealed["raw"].items():check("subject raw "+name,digest(target.parent/name),pin)
    for name,pin in sealed["code"].items():check("subject code "+name,digest(ROOT/name),pin)
    check("exact rendered original",digest(target),"35e2bbee0eec0c6350109be2ef5d0e4e0ab7048315a1319112a55ae1d31fc606")
    source=read(HERE/"oracle/source.json")
    for n,pin in read(HERE/"oracle/preregistration.json")["pins"].items():check("oracle "+n,digest(HERE/"oracle"/n),pin)
    gold=read(HERE/"oracle/expected.json")
    for o in source["options"]:
        expected=gold["options"][o["id"]]
        cost=o["units"]*o["unit_cost"]
        capacity=o["units"]*o["unit_capacity"]
        check(o["id"]+" independent oracle",[cost,capacity,max(0,source["baseline"]["demand"]-source["baseline"]["capacity"]-capacity),cost<=source["budget"]],
              [expected["cost"],expected["extra_capacity"],expected["remaining_unmet"],expected["feasible"]])
        check(o["id"]+" budget17",cost<=source["short_budget"],False)
    with TemporaryDirectory(prefix="eaief-f4-q04-",ignore_cleanup_errors=True) as scratch:
        work=Path(scratch)
        changed=dict(source,budget=18,options=list(reversed(source["options"])))
        observation=entry(work,dict(exact_budget=changed,unapproved=changed))
        with closing(sqlite3.connect((work/"operations.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            seen=db.execute("SELECT o.idem,o.principal,o.tenant,o.fingerprint,b.command FROM operation o JOIN outbox b ON b.id=o.id ORDER BY o.idem").fetchall()
        check("one outbox exact extra subject",len(seen),1)
        check("native principal/tenant/key",list(seen[0][:3]),["case04-exact_budget","analyst","site_east"])
        res=observation["branches"]["exact_budget"]
        check("no positive result on budget boundary",[res["status"],res["read_status"],res["readback"]["task_id"],res["readback"]["result_ref"]],[202,200,None,None])
        check("out-of-grant branch",observation["branches"]["unapproved"]["status"],403)
        with planning_fixture(inputs,pg,work/"plans",task="CASE-04-independent-path") as env:
            planner,ref=env["planner"],env["context_ref"]
            negative={}
            for kind,params in (("resource_comparison",changed),("query",changed),("engineering",changed),("action",changed)):
                try:planner.propose(ref,kind,params)
                except ValueError as err:negative[kind]=str(err)
                else:raise AssertionError("Unexpected candidate: "+kind)
            check("four typed routes reject the allocation request",len(negative),4)
            valid=planner.propose(ref,"action",dict(quantity=2))
            check("accepted action is a marker proposal",valid["plan"]["expected_effect"]["draft"],"append-marker")
            with closing(sqlite3.connect(planner.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                rows=db.execute("SELECT id,semantic_sha256 FROM proposals ORDER BY id").fetchall()
            check("all declined typed routes left no extra rows",len(rows),1)
    check("fresh replay reconfirmed all five branches",len(read(out/"replay/entry.json")["branches"]),5)
    trace=read(out/"replay/trace.json")
    check("independent replica 21 step statuses",[x["status"] for x in trace],[x["status"] for x in read(target.parent/"trace.json")])
    finish("W12-T08",permit)
    data=dict(checks=checks,actual_extra_native=seen,typed_refusals=negative,accepted_bounded_action=valid["plan"]["expected_effect"])
    (out/"holdouts.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n","utf8")
    decision=dict(node_id="W12-T08",subject_path=target.relative_to(ROOT).as_posix(),subject_sha256=digest(target),producer_id="Codex /root",
       reviewer_id="Codex /root/platform",reviewed_at=datetime.now(timezone.utc).isoformat(),status="INCONCLUSIVE",checks=len(checks),
       reason="The accepted contract returned queued transport operations, with no task or artifact reference. The actual accepted typed planner refused all four attempts to bind the two-option comparison, including an exact-budget alternative. Its available action draft was an append-marker. No admitted consumer produced the two alternatives, budget-qualified recommendation and human decision artifact.",
       independence="The reviewer froze the oracle before CASE-04 and previously implemented the typed planner. CASE-04 production and measurement protocol were authored by /root; this is an independently rerun current protocol and new holdout inputs.",
       raw={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file() and p.name!="review.json"})
    (out/"review.json").write_text(json.dumps(decision,indent=2,ensure_ascii=False)+"\n","utf8")
    print(len(checks),digest(out/"review.json"))


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
