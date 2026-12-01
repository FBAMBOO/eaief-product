"""Test five outcome states, independent signed readback and keyed numerical differences."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from datetime import datetime,timezone
import gc
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(Path(__file__).parent))
from validation_fixture import validation_fixture


def write(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,sort_keys=True)+"\n","utf8")


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    results=[]
    def check(name,actual,want):
        results.append(dict(test=name,actual=actual,expected=want,passed=actual==want))
        if actual!=want:
            write(out/"failure.json",results[-1])
            raise AssertionError(results[-1])
    def deny(name,f):
        try:f()
        except (PermissionError,ValueError):observed="denied"
        else:observed="released"
        check(name,observed,"denied")
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        with validation_fixture(inputs,pg,Path(tmp)) as env:
            port=env["validator"]
            gold=env["gold"]
            swapped=deepcopy(gold)
            swapped[0][2],swapped[1][2]=swapped[1][2],swapped[0][2]
            nullable=deepcopy(gold)
            nullable[0][2]=None
            wrongtype=deepcopy(gold)
            wrongtype[0][3]=True
            quick=env["register"]
            trace={}
            def measure(name,status,**options):
                subject,_,_=quick(name,**options)
                x=port.evaluate(subject)
                trace[name]=x
                check(name+" status",x["validation"]["status"],status)
                check(name+" original subject",x["validation"]["subject_ref"],subject)
                check(name+" independent validator",x["validation"]["producer_ref"],"site_east:M09")
                check(name+" frozen version",x["validation"]["test_version"],env["proposal"]["plan"]["parameter_values"]["test_version"])
                return x
            good=measure("signed-match","pass")
            check("two separate primary-source observations",len(good["validation"]["evidence_refs"]),2)
            check("four individually matched keys",good["validation"]["actual"]["keys"],4)
            check("fresh reopening",port.reopen(good["reference"]),good)
            measure("reordered","pass",readback_rows=list(reversed(gold)))
            bad=measure("swapped-key-equal-total","fail",artifact_rows=swapped)
            check("both wrong groups named",len(bad["differences"]),2)
            measure("absent-key","fail",artifact_rows=gold[:-1])
            measure("duplicate-key","fail",artifact_rows=gold+[gold[0]])
            measure("one-unobserved-value","inconclusive",artifact_rows=nullable)
            measure("bool-is-not-a-measure","inconclusive",readback_rows=wrongtype)
            measure("receipt-output-disagrees","fail",readback_rows=swapped)
            measure("missing-artifact","inconclusive",omit=["artifact"])
            measure("missing-readback","inconclusive",omit=["readback"])
            measure("trusted-not-run","not_run",disposition="not_run",omit=["readback","artifact"])
            measure("trusted-non-applicability","not_applicable",disposition="not_applicable",omit=["readback","artifact"])
            measure("contradictory-not-run","inconclusive",disposition="not_run")
            measure("wrong-artifact-from-same-signer","inconclusive",readback_change={"artifact_sha256":"0"*64})
            measure("unrelated-key-claim","inconclusive",readback_change={"issuer":"artifact-writer"})
            measure("timeout-readback","inconclusive",readback_change={"status":"timeout"})
            measure("withdrawn-test","inconclusive",spec_change={"valid_until":env["clock"][0]})
            measure("untrusted-pass-label","inconclusive",readback_change={"status":"pass"})
            measure("collected-before-permit","inconclusive",artifact_change={"collected_at":env["clock"][0]-120})
            measure("future-readback","inconclusive",readback_change={"collected_at":env["clock"][0]+2})
            measure("honest-evidence-wrong-plan","inconclusive",readback_change={"plan_digest":"4"*64})
            measure("wrong-captured-watermark","inconclusive",readback_change={"watermark":"f"*64})
            measure("other-receiver-test","inconclusive",readback_change={"test_version":"unreviewed"})
            subject,artifact,readback=quick("changed-after-review")
            original=port.evaluate(subject)
            env["put"]("readback",subject,readback,key=env["keys"]["artifact-writer"])
            check("signed-by-producer-not-receiver",port.evaluate(subject)["validation"]["status"],"inconclusive")
            deny("archived pass lost its primary readback",lambda:port.reopen(original["reference"]))
            env["put"]("readback",subject,readback)
            check("separately witnessed recovery",port.evaluate(subject)["validation"]["status"],"pass")
            with closing(sqlite3.connect(env["authority"])) as db,db:
                db.execute("UPDATE specification SET gold=? WHERE id=?",(b"[]",subject["id"]))
                db.commit()
                check("changed immutable gold",port.evaluate(subject)["validation"]["status"],"inconclusive")
            with closing(sqlite3.connect(env["registry_origin"])) as db,db:
                db.execute("DELETE FROM ref_reader WHERE id=?",(subject["id"],))
                db.commit()
                deny("revocation during later read",lambda:port.evaluate(subject))
                deny("old result no longer disclosed",lambda:port.reopen(original["reference"]))
            for k,v in (("tenant","site_west"),("revision",True),("kind","action")):
                deny("invalid typed subject "+k,lambda:port.evaluate(dict(subject,**{k:v})))
            write(out/"validation-observations.json",trace)
            with closing(sqlite3.connect(port.ledger)) as db:
                states=Counter(json.loads(r[0])["validation"]["status"] for r in db.execute("SELECT record FROM validations"))
                check("real persisted five-state denominator",sorted(states),["fail","inconclusive","not_applicable","not_run","pass"])
                write(out/"ledger-states.json",states)
        gc.collect()
    write(out/"checks.json",results)
    node="W07-T03"
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    current=json.loads((dispatch/"current.json").read_bytes())
    records=json.loads((dispatch/current["registry"]["path"]).read_bytes())["records"]
    accepted=records.get(node,{}).get("status")=="ACCEPTED"
    if not accepted and node not in json.loads((dispatch/current["dispatch"]["path"]).read_bytes())["ready_product_cards"]:
        raise ValueError("Ineligible")
    card=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    components=["src/eaief/validation/__init__.py","src/eaief/validation/observation.sql","src/eaief/validation/specification.sql",
        "tests/validation/validation_fixture.py","tests/validation/keyed_validation.py","src/eaief/planning/__init__.py","tests/planning/capability_fixture.py"]
    summary=dict(node_id=node,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),assertions=len(results),
        inputs={p:sha(inputs/p) for p in card["detail"]["inputs"]+["E1/labs/integration/evidence/P08-r4/results.jsonl"]},
        components={p:sha(ROOT/p) for p in components},upstream_subjects={k:records[k]["subject_sha256"] for k in card["deps"]},
        evidence={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()},
        replay="service/python -I -B tests/validation/keyed_validation.py .runtime/verified <pg bin> <fresh-dir>",
        scope="Independent validator on current SIM subject and query plan, separate signed artifact/readback sources and keyed matched-window oracle; five typed outcomes.",
        limits="Synthetic product-grade matched-window observations only; no external business gold, model benchmark, F4 permission or F5 acceptance.")
    if accepted:summary.update(purpose="read_only_replay",accepted_subject_sha256=records[node]["subject_sha256"])
    write(out/"manifest.json",summary)
    print(node,len(results),sha(out/"manifest.json"))


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
