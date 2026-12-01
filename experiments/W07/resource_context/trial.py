"""Run isolated CAP-04 M04/M05 interoperability against the unchanged registered workspace."""
from argparse import Namespace
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = ROOT / "integrations/20261126/W12-T08"
INPUTS = ROOT / ".runtime/verified"
TASK = "CASE-04"
sys.path[:0] = [str(HERE), str(BUILD), str(ROOT / "tests/context"), str(ROOT / "src")]
from candidate import ResourceContext, canonical, check, documents, qualify
import launch
from context_fixture import authority
from eaief.context import ContextService
from native_model import LocalModel


def encode(path,obj):
    path.write_bytes((json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode())


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def atom(kind,obj):
    return dict(tenant="A",scope="isolated/"+TASK,kind=kind,text=canonical(obj).decode(),
                unit="descriptive SIM record",root="sha256:"+sha256(canonical(obj)).hexdigest(),
                approved=True,valid_from=0,valid_until=100,known=1)


def run(system_python, out):
    out.mkdir(parents=True,exist_ok=False)
    temp=Path(gettempdir())
    pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    oracle=ROOT/"tests/system/cases/CASE-04/oracle"
    check(digest(BUILD/"build.json")=="beac99c332e63b35041a314a6bb22fec3a60ba1e6ec0d87d85e0c00c48423b29","Wrong base product")
    check(digest(oracle/"source.json")=="f6fd27f7ade2c62577ebd6f1522277d6bedfef711ac0d4e36fb1d6ecc5f5afa1","Original source changed")
    check(digest(oracle/"expected.json")=="c9751abf9c4a0b81124a0229654a9343d6ecf2716ed3fd3f6a8b0d2278f69382","Independent oracle changed")
    launch.verify()
    from adapters.agent.reference.session_store import decode
    from eaief.ui.__main__ import http
    from overlay import ACTOR, TENANT, provisions
    raw=(oracle/"source.json").read_bytes()
    source=json.loads(raw)
    gold=json.loads((oracle/"expected.json").read_bytes())
    meter=LocalModel(INPUTS,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    checks=[]

    def observe(name, actual, expected):
        checks.append(dict(test=name,actual=actual,expected=expected))
        encode(out/"checks.json",checks)
        check(canonical(actual)==canonical(expected),name)

    def refused(action):
        try:action()
        except (PermissionError,ValueError):return True
        return False

    with TemporaryDirectory(prefix="eaief-resource-ctx-",ignore_cleanup_errors=True) as folder:
        work=Path(folder)
        origin=work/"source.sqlite"
        with ZipFile(BUILD/"overlay.zip") as archive:
            provisions(origin,archive.read("sample.json"))
        with closing(sqlite3.connect(origin)) as db,db:
            db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(TENANT,ACTOR,TASK,raw))
        args=Namespace(inputs=INPUTS,pg_bin=pg,query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",
                       validator_python=system_python,packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125",
                       session_file=work/"session",source_db=origin,port=0)
        with launch.workspace(args):
            session=decode(args.session_file.read_bytes())
            def request(path,body=None):
                status,data,_=http(session["port"],session["actors"][ACTOR],path,body)
                if status!=200:raise PermissionError("Current workspace request returned "+str(status))
                return json.loads(data)
            def current():
                principal=request("/api/views")["principal"]
                task,=[t for t in request("/api/views/U01")["items"] if t["id"]==TASK]
                command=dict(operation="impact",record_id=TASK,revision=task["revision"],parameters={})
                impact=request("/api/views/U05",command)["result"]["summary"]
                with closing(sqlite3.connect(origin.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                    record=db.execute("SELECT body FROM current_sources WHERE tenant=? AND actor=? AND task=? AND enabled=1",
                                      (TENANT,ACTOR,TASK)).fetchone()
                if record is None:raise PermissionError("Current source unavailable")
                return qualify(record[0],principal,task,impact),record[0]
            state,_=current()
            observe("independent keyed gold",state["findings"]["options"],gold["options"])
            docs=documents(state,source)
            req=dict(tenant="A",scope="isolated/"+TASK,as_of=18,epoch=4,required=list(docs))
            case=dict(case=TASK,req=req,snap=dict(items=[atom(k,v) for k,v in docs.items()]),
                      question=state["prompt"],options=[],unit=source["unit"])
            with authority(INPUTS,pg,work,[case]) as a:
                gate=a["gate"]
                source_db=a["gate_db"]
                initial=json.loads(source_db.execute("SELECT document FROM task_specs WHERE task=? AND stage='G2'",(TASK,)).fetchone()[0])
                binding=dict(initial["binding"],snapshot=state["raw_sha256"])
                profile=gate.registry[("CAP-04","G2")]
                limited=dict(caps=["CAP-04"],binding=binding,evidence={},policy="permit",
                             vector=dict.fromkeys(gate.engine.DIMENSIONS,0),
                             facts=dict(staffing_decision=False,staffing_action=False,state_change=False))
                def specify(document):
                    cursor=source_db.execute("UPDATE task_specs SET document=?,serial=serial+1 WHERE task=? AND stage='G2'",
                                             (canonical(document).decode(),TASK))
                    check(cursor.rowcount==1,"Expected exactly one current local policy")
                    return gate.evaluate(TASK,"G2")
                first=specify(limited)
                grants=dict(a["grants"][TASK],gate_snapshot=binding["snapshot"],prompt_suffix="",model_options={},
                            token_budget=8192,output_cap=1)
                a["grant"](TASK,2,grants)
                def credential(name):
                    current()
                    return a["resolve_credential"](name)
                ctx=ContextService(a["catalog"],gate,work/"contexts.sqlite",meter.tokenize,credential)
                service=ResourceContext(ctx,current)
                observe("original hard qualification absent",[first["decision"],len(first["gaps"])>0],["Blocked",True])
                observe("blocked gate prevents preparation",refused(lambda:service.prepare(TASK)),True)
                findings=state["findings"]
                current_items={}
                for i,kind in enumerate(docs):
                    fact=a["catalog"].resolve(TASK+"/item-"+str(i),"context_item",18,18)
                    check(fact["status"]=="fact" and json.loads(fact["value"]["text"])==docs[kind],"Missing native source "+kind)
                    current_items[kind]=dict(ref=fact["evidence"],snapshot=fact["snapshot"],revision=fact["version"],value=fact["value"])
                good={
                    "G2:claim_evidence":state["raw_sha256"]==digest(oracle/"source.json") and findings["initial_unmet"]==gold["initial_unmet"],
                    "G2:conflict":findings["counterevidence_unmet"]==gold["counterevidence_unmet"] and findings["causal_claim"]=="unsupported",
                    "G2:valid_time":all(x["value"]["valid_from"]<=18<x["value"]["valid_until"] for x in current_items.values()),
                    "G2:known_at":all(x["value"]["known"]<=18 for x in current_items.values()),
                    "G2:authority":source["policy"]["role"]=="analyst" and all(x["ref"].get("sha256") for x in current_items.values()),
                    "G2:permissions":source["policy"]["allowed"]=="read-only comparison" and current()[0]==state,
                    "CAP-04:G2:hard_constraints":findings["budget"]==source["budget"] and findings["state"]=="pending_human_decision",
                    "CAP-04:G2:alternatives":canonical(findings["options"])==canonical(gold["options"]),
                    "CAP-04:G2:uncertainty":findings["causal_claim"]==gold["causal_claim"],
                    "CAP-04:G2:counterevidence":findings["counterevidence_unmet"]==gold["counterevidence_unmet"],
                    "CAP-04:G2:risk_scope":all("remaining_unmet" in r and "feasible" in r for r in findings["options"].values()),
                    "CAP-04:G2:scope_boundary":docs["tool"]["execution_authority"] is False and source["policy"]["execution_approval"] is None,
                }
                witness=dict(task=TASK,scope="bounded local technical validation emulator",resource=state,native=current_items,gold_sha256=digest(oracle/"expected.json"),predicates=good)
                witness_sha=sha256(canonical(witness)).hexdigest()
                evidence={}
                for r in profile["obligations"]:
                    key=r["id"]
                    if good.get(key) is True:
                        evidence[key]=[dict(binding=binding,id="SIM-local-observation:"+witness_sha+"#"+key,permit="permit",
                            source_class=r["required_type"],field=key,root=witness_sha,validator=r["validator"],
                            author="isolated-resource-source",authority=r["evidence_rule"]["authority_rule_ref"],observed=100,
                            expires=200,outcome="pass",polarity="supports",conflict=False)]
                qualified=specify(dict(limited,evidence=evidence))
                observe("12 resource checks, scoped G2", [sum(good.values()),qualified["decision"]],[12,"Ready"])
                rev1=service.prepare(TASK)
                packet1=service.reopen(rev1)
                sent1=service.deliver(rev1)
                observe("V1 native receiver IDs",a["receiver"][-1]["body"]["prompt"],meter.tokenize(packet1["prompt"]))
                observe("no executable tool grant", [packet1["context"]["tool_refs"],packet1["context"]["budget"]["tool_calls"]],[[],0])
                note=atom("revision-note",findings)
                a["item"](TASK,TASK+"/qualified-result",dict(note,tenant=TENANT))
                a["grant"](TASK,3,dict(grants,entities=grants["entities"]+[TASK+"/qualified-result"],
                                       required=grants["required"]+["revision-note"]))
                observe("V1 expires on authorized source revision",refused(lambda:service.reopen(rev1)),True)
                rev2=service.prepare(TASK)
                packet2=service.reopen(rev2)
                observe("same context identity and revision lineage",[rev2["id"],rev2["revision"],packet2["context"]["previous_revision"]],[rev1["id"],2,1])
                sent2=service.deliver(rev2)
                observe("V2 native receiver IDs",a["receiver"][-1]["body"]["prompt"],meter.tokenize(packet2["prompt"]))
                observe("cross-task refused",refused(lambda:service.prepare("other")),True)
                full=specify(dict(limited,evidence=evidence,facts=dict(limited["facts"],staffing_decision=True)))
                observe("full staffing floors not released",[full["decision"],sorted(row["requirement"] for row in full["gaps"])],
                        ["Blocked",["CAP-04:G2:capacity","CAP-04:G2:fairness"]])
                observe("staffing scope cannot reuse descriptive context",refused(lambda:service.deliver(rev2)),True)
                restored=specify(dict(limited,evidence=evidence))
                with closing(sqlite3.connect(origin)) as db,db:
                    db.execute("UPDATE current_sources SET enabled=0 WHERE task=?",(TASK,))
                observe("source revocation prevents further projection",refused(lambda:service.prepare(TASK)),True)
                observe("only the two actually authorized local receipts",len(a["receiver"]),2)
                with closing(sqlite3.connect(gate.ledger.resolve().as_uri()+"?mode=ro",uri=True)) as reader:
                    gates=reader.execute("SELECT serial,receipt,source_pin FROM reports ORDER BY seq").fetchall()
                with closing(sqlite3.connect((work/"contexts.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as reader:
                    stored=reader.execute("SELECT tenant,actor,id,revision,semantic_pin FROM contexts ORDER BY revision").fetchall()
                observe("two independently read durable packages",[r[3] for r in stored],[1,2])
                encode(out/"profile-and-gaps.json",dict(profile=profile,initial=first,descriptive=qualified,staffing=full,restored=restored,source_receipts=gates))
                encode(out/"provenance.json",witness)
                encode(out/"projections.json",dict(v1=packet1,v2=packet2,refs=[rev1,rev2],records=stored,receipts=[sent1,sent2],receiver=a["receiver"],tokenizer=meter.pins["llama-tokenize.exe"]))
    result=dict(node_id="W12-T08",producer_id="Codex /root/platform",measured_at=datetime.now(timezone.utc).isoformat(),
                schema="eaief-isolated-research-candidate-v1",operation="Independently qualify a read-only CAP-04 evidence-to-context adapter for future isolated integration",
                limits=["Synthetic local descriptive approval and M09 slot validation emulator; enterprise decisions, staffing authority, and an adopted M09 resource validator remain unavailable.",
                        "Real token projection to a bounded loopback measurement receiver, with zero executable tools. No model inference or allocation.",
                        "The candidate has no current F4 permit, changes no adopted product, and makes no new CASE-04 or enterprise qualification."],
                base_sha256=digest(BUILD/"build.json"),source_files={str(p.relative_to(ROOT).as_posix()):digest(p) for p in (HERE/"candidate.py",Path(__file__),ROOT/"tests/context/context_fixture.py",ROOT/"tests/context/native_model.py")},
                checks=len(checks),raw={p.name:digest(p) for p in sorted(out.glob("*.json"))})
    encode(out/"manifest.json",result)
    print(digest(out/"manifest.json"),len(checks))


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
