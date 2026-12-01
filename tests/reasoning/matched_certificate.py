"""Run the M06 certificate against signed native SQLite facts, current PG catalog and M05/M04."""
from contextlib import closing
from datetime import datetime,timezone
from fractions import Fraction
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from context_fixture import authority
from eaief.context import ContextService
from eaief.reasoning import Reasoner,TABLES,root_hash


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n","utf8")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def native(inputs,path,change=None):
    spec=importlib.util.spec_from_file_location("m06_signed_fixture",inputs/"F11/input_v1/pilot/fixture.py")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with closing(module.make_db()) as original,closing(sqlite3.connect(path)) as db:
        original.backup(db)
        if change:
            db.executescript(change)
        return {name:db.execute("SELECT * FROM "+name+" ORDER BY 1,2,3").fetchall() for name in TABLES}


def fixture(name,roots,*,required=None):
    scope="matched-window/"+name
    docs=[dict(tenant="A",scope=scope,kind=k,text="Native source table "+k,unit="items/hours",
               root=v,approved=True,valid_from=0,valid_until=100,known=1) for k,v in roots.items()]
    return dict(case=name,req=dict(tenant="A",scope=scope,as_of=18,epoch=4,required=required or list(roots)),
                snap=dict(items=docs),question="Compare matched periods for "+name,options=[-2,0,2],unit="items/hour")


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(name=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            write(out/"failure.json",checks[-1])
            raise AssertionError(checks[-1])
    def deny(name,fn):
        try:fn()
        except (PermissionError,ValueError):observed="denied"
        else:observed="released"
        check(name,observed,"denied")
    signed=json.loads((inputs/"F11/input_v1/pilot/actual_run.json").read_bytes())
    params=dict(m1="2026-10",m2="2026-11",cutoff=20)
    changes={
        "baseline":None,
        "perturbed":"UPDATE work_fact SET units=units+1 WHERE work_mode='production' AND work_date>='2026-11-01' AND employee_id='e1';",
        "null-measure":"UPDATE work_fact SET units=NULL WHERE work_id='2026-10-01:e1:w1';",
        "unmatched":"DELETE FROM time_fact WHERE employee_id='e2' AND work_date='2026-11-03' AND work_mode='production';",
        "zero-day":"UPDATE time_fact SET hours=0 WHERE employee_id='e1' AND work_date='2026-10-01' AND work_mode='production';",
        "overlap":"INSERT INTO employee_dim VALUES('e1','other','2026-10-02','2026-10-03');",
        "invalid-date":"UPDATE employee_dim SET valid_until='9999-51-09' WHERE team='B';",
        "extra-day":"INSERT INTO work_fact VALUES('excluded','e2','2026-11-21','production',312);"
                    "INSERT INTO time_fact VALUES('excluded','e2','2026-11-21','production',1);",
    }
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        directory=Path(tmp)
        roots={}
        counts={}
        for name,mutation in changes.items():
            tables=native(inputs,directory/(name+".sqlite"),mutation)
            roots[name]={k:root_hash(v) for k,v in tables.items()}
            counts[name]={k:len(v) for k,v in tables.items()}
        roots["counter"]={**roots["baseline"],"counterevidence":"sha256:"+sha256(b"counterexample").hexdigest()}
        roots["missing"]={k:v for k,v in roots["baseline"].items() if k!="time_fact"}
        cases=[fixture(k,v) for k,v in roots.items()]
        cases[-2]=fixture("counter",roots["counter"],required=list(TABLES))
        write(out/"native-roots.json",dict(roots=roots,row_counts=counts))
        with authority(inputs,pg,directory,cases) as a:
            svc=ContextService(a["catalog"],a["gate"],directory/"contexts.sqlite",lambda s:[1],a["resolve_credential"])
            ledger=directory/"certificates.sqlite"
            def reasoner(name):
                source=directory/((name if name in changes else "baseline")+".sqlite")
                return Reasoner(svc,inputs,source,ledger)
            refs={c["case"]:svc.prepare(c["case"],c["question"],"full") for c in cases}
            port=reasoner("baseline")
            def issue(**kwargs):
                return port.issue(refs["baseline"],params,**kwargs)
            initial=issue()
            write(out/"certificate.json",initial)
            check("schema outcome",initial["certificate"]["outcome"],"supported")
            oracle=signed["decomposition"]
            expected={"rate":str(Fraction(str(oracle["within_team_component"]))),
                      "mix":str(Fraction(str(oracle["mix_component"]))),"delta":str(Fraction(str(oracle["absolute_change"])))}
            check("frozen independent decomposition",initial["result"]["association"],expected)
            values=["month","team","units","hours","productivity"]
            check("frozen four team/period numerical rows",initial["result"]["groups"],[[r[k] for k in values] for r in signed["query_rows"]])
            check("reopen identical object",port.reopen(initial["reference"]),initial)
            check("reissue same reference",issue()["reference"],initial["reference"])
            check("another process instance",reasoner("baseline").reopen(initial["reference"]),initial)
            for claim in ("causal","recommendation"):
                observed=issue(claim=claim)
                check(claim+" unsupported certificate",observed["certificate"]["outcome"],"inconclusive")
                check(claim+" has no asserted result",observed["result"][claim],None)
                check(claim+" supported arithmetic survives",observed["result"]["association"],expected)
            rows=a["observer"].execute("""SELECT entity_id,locator,source_digest,revision,attested,authorized
                    FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id LIKE 'baseline/item-%' ORDER BY entity_id""").fetchall()
            write(out/"independent-source-rows.json",rows)
            premises=initial["certificate"]["premise_refs"]
            check("all source independently observed",sorted(r["id"] for r in premises),sorted(r[2] for r in rows))
            for idx,r in enumerate(rows):
                check("source attestation "+str(idx),list(r[3:]),[1,True,True])
                check("source locator "+str(idx),r[1],"local-evidence/"+r[2])
            for name,why in (("null-measure","unknown_measure"),("unmatched","unmatched_fact_grain"),("zero-day","zero_or_unknown_denominator"),
                            ("overlap","ambiguous_dimension"),("invalid-date","invalid_dimension"),("missing","missing_or_ambiguous_premise"),
                            ("counter","counterevidence_or_gap")):
                observed=reasoner(name).issue(refs[name],params)
                check(name+" classified",observed["reason"],why)
                check(name+" zero strong claim",observed["result"]["association"],None)
                check(name+" inconclusive",observed["certificate"]["outcome"],"inconclusive")
                if name=="counter":
                    check("counterevidence trace",len(observed["certificate"]["counterevidence_refs"]),1)
            masked=svc.prepare("counter",cases[-2]["question"],"reference")
            deny("compact context can omit non-required counterevidence",lambda:reasoner("counter").issue(masked,params))
            check("changed native authorized observation",reasoner("perturbed").issue(refs["perturbed"],params)["result"]["association"],
                  {"rate":"-4/5","mix":"-1","delta":"-9/5"})
            check("out-of-window day excluded",reasoner("extra-day").issue(refs["extra-day"],params)["result"],initial["result"])
            check("timeout",issue(timeout_ms=0)["reason"],"timeout")
            check("recovered issued baseline",issue()["certificate"]["outcome"],"supported")
            for idx,p in enumerate(({**params,"cutoff":True},{**params,"cutoff":0},{**params,"m1":"2026-13"},
                                   {**params,"m2":"2025-10"},dict(params,control="unsupported"))):
                deny("parameter schema "+str(idx),lambda p=p:port.issue(refs["baseline"],p))
            for idx,patch in enumerate(({"kind":"source"},{"revision":True},{"tenant":"site_west"},{"id":"absent"})):
                deny("certificate scope "+str(idx),lambda patch=patch:port.reopen(dict(initial["reference"],**patch)))
            for idx,bad in enumerate(({"claim":"guess"},{"timeout_ms":True},{"timeout_ms":-1},{"timeout_ms":5001})):
                deny("unsupported method "+str(idx),lambda bad=bad:issue(**bad))
            with closing(sqlite3.connect(ledger)) as db,db:
                key=initial["reference"]["id"]
                body=db.execute("SELECT body FROM certificates WHERE id=?",(key,)).fetchone()[0]
                changed=json.loads(body)
                changed["roots"]["work_fact"]="changed"
                db.execute("UPDATE certificates SET body=? WHERE id=?",(json.dumps(changed),key))
                db.commit()
                deny("changed archived proof",lambda:port.reopen(initial["reference"]))
                db.execute("UPDATE certificates SET body=? WHERE id=?",(body,key))
            def alter_native(delta):
                with closing(sqlite3.connect(directory/"baseline.sqlite")) as changed,changed:
                    changed.execute("UPDATE work_fact SET units=units+? WHERE work_id='2026-10-01:e1:w1'",(delta,))
            alter_native(1)
            check("retained reference with mutated native table",issue()["reason"],"premise_material_changed")
            deny("old proof cannot republish after material change",lambda:port.reopen(initial["reference"]))
            alter_native(-1)
            reopen=svc.reopen
            counter=[]
            def change_at_final_read(ref):
                result=reopen(ref)
                counter.append(1)
                if len(counter)==2:alter_native(1)
                return result
            svc.reopen=change_at_final_read
            check("native change during final M03 authorization",issue()["reason"],"premise_material_changed")
            svc.reopen=reopen
            alter_native(-1)
            with closing(sqlite3.connect(ledger)) as db:
                before=db.execute("SELECT COUNT(*) FROM certificates").fetchone()[0]
            a["grant"]("baseline",2,{"allow":False})
            deny("revocation invalidates stored certificate",lambda:port.reopen(initial["reference"]))
            deny("revoked source cannot issue",issue)
            check("no model or destination contact",len(a["receiver"]),0)
            with closing(sqlite3.connect(ledger)) as db:
                check("current denial made no certificate",db.execute("SELECT COUNT(*) FROM certificates").fetchone()[0],before)
        gc.collect()
    (out/"checks.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False,sort_keys=True)+"\n" for r in checks),"utf8")
    node="W07-T01"
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    curr=json.loads((dispatch/"current.json").read_bytes())
    reg=json.loads((dispatch/curr["registry"]["path"]).read_bytes())["records"]
    accepted=reg.get(node,{}).get("status")=="ACCEPTED"
    if not accepted and node not in json.loads((dispatch/curr["dispatch"]["path"]).read_bytes())["ready_product_cards"]:
        raise ValueError("Card is ineligible")
    card=next(c for c in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if c["id"]==node)
    names=["src/eaief/reasoning/__init__.py","tests/reasoning/matched_certificate.py","tests/context/context_fixture.py",
           "tests/catalog/source_fixture.py","src/eaief/context/__init__.py"]
    manifest=dict(node_id=node,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),
        assertions=len(checks),components={p:digest(ROOT/p) for p in names},
        upstream_subjects={k:reg[k]["subject_sha256"] for k in card["deps"]},
        inputs={p:digest(inputs/p) for p in card["detail"]["inputs"]+["F11/input_v1/pilot/"+p for p in ("actual_run.json","fixture.py","query_sqlite.sql")]},
        replay="service/python -I -B tests/reasoning/matched_certificate.py .runtime/verified <pg bin> <fresh-dir>",
        scope="Matched period native SIM arithmetic with three currently delegated source roots. Full M05 context, independent authority, SQL and ledger.",
        limits="No causal identification, automatic recommendation, corporate data or business acceptance.",
        evidence={p.name:digest(p) for p in sorted(out.iterdir()) if p.is_file()})
    if accepted:manifest.update(purpose="read_only_replay",accepted_subject_sha256=reg[node]["subject_sha256"])
    write(out/"manifest.json",manifest)
    print(node,len(checks),digest(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
