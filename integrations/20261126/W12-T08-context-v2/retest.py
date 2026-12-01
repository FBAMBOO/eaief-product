"""Formal CASE-04 driver. The first operation requires a current permit for this exact integrated build."""
from argparse import Namespace
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import inspect
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
BUILD=HERE/"build.json"
NODE="W12-T08"
sys.path[:0]=[str(HERE),str(ROOT/"tests/system")]
from permit_guard import start,finish
import launch


def write(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


def run(validator,out):
    if "build" not in inspect.signature(start).parameters:raise RuntimeError("new version of CASE-04 test authorization required to bind this build digest")
    binding=start(NODE,build=BUILD)
    protocol_path=HERE/"retest-protocol.json"
    registered=binding["integration_build"]["retest_protocol"]["protocol"]
    if (ROOT/registered["path"]).resolve()!=protocol_path or sha256(protocol_path.read_bytes()).hexdigest()!=registered["sha256"]:
        raise ValueError("The current permit covers a different CASE-04 protocol")
    protocol=json.loads(protocol_path.read_bytes())
    if (protocol["schema"]!="eaief-isolated-retest-protocol-v1" or protocol["node_id"]!=NODE
        or protocol["manifest_sha256"]!=sha256(BUILD.read_bytes()).hexdigest()
        or ROOT/protocol["driver_path"]!=Path(__file__).resolve() or protocol["driver_sha256"]!=sha256(Path(__file__).read_bytes()).hexdigest()):
        raise ValueError("The CASE-04 protocol or driver differs from its recorded build")
    for relative,pin in (protocol["support"]|protocol["frozen_inputs"]).items():
        candidate=(ROOT/relative).resolve()
        if not candidate.is_relative_to(ROOT) or sha256(candidate.read_bytes()).hexdigest()!=pin:
            raise ValueError("Frozen CASE-04 protocol input changed")
    launch.verify()
    from observations import verify_chain
    out.mkdir(parents=True,exist_ok=False)
    write(out/"permit-start.json",binding)
    from jsonschema import Draft202012Validator
    from adapters.agent.reference.session_store import decode
    from eaief.ui.__main__ import http
    from overlay import ACTOR,TENANT,provisions
    task="CASE-04"
    oracle=ROOT/"tests/system/cases/CASE-04/oracle"
    seal=json.loads((oracle/"preregistration.json").read_bytes())
    if sha256((oracle/"preregistration.json").read_bytes()).hexdigest()!="3e204e2447fba3cbc35dc1eab11dbf5a58155a614c551c73252984278d7dc7bc":
        raise ValueError("The independent CASE-04 oracle changed")
    for name,pin in seal["pins"].items():
        if sha256((oracle/name).read_bytes()).hexdigest()!=pin:raise ValueError("Changed registered input")
    source=json.loads((oracle/"source.json").read_bytes())
    gold=json.loads((oracle/"expected.json").read_bytes())
    inputs=ROOT/".runtime/verified"
    spec=next(n["detail"]["case_spec"] for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==NODE)
    prompt=spec["steps"][0]["expected_artifact_or_state"]
    definitions=json.loads((inputs/"F11/contracts/eaief.v2.schema.json").read_bytes())["$defs"]
    dom=dict(domains=["resource-comparison"],environment="SIM",purpose="read-only comparison",
             resource_ids=[task],data_classes=["internal"],constraints=["no allocation","human decision"])
    typed=dict(task_id=task,tenant=TENANT,revision=1,goal=prompt,capabilities=["CAP-04"],scope=dom,criteria=[spec["expected_final"]],
        ambiguities=["causal interpretation"],risk="unknown",template_version="signed/F11",parent_task_ref=None,producer_ref="M01")
    Draft202012Validator({"$ref":"#/$defs/TaskSpecification","$defs":definitions}).validate(typed)
    checks=[]
    def verify(name,actual,wanted):
        matched=json.dumps(actual,sort_keys=True)==json.dumps(wanted,sort_keys=True)
        checks.append(dict(test=name,observed=actual,expected=wanted,passed=matched))
        write(out/"checks.json",checks)
        if not matched:
            write(out/"failed-checks.json",checks)
            raise AssertionError(name)
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        work=Path(temp)
        source_db=work/"source.sqlite"
        with ZipFile(HERE/"overlay.zip") as archive:
            provisions(source_db,archive.read("sample.json"))
        cache=Path(gettempdir())
        args=Namespace(inputs=inputs,pg_bin=cache/"eaief-dev-51fad9a6/core-pg/pgsql/bin",query_python=cache/"e3q11a/dbt/python.exe",
            dbt_python=cache/"e3q11c/dbt/python.exe",validator_python=validator,packages=cache/"eaief_e2_reportviewer_packages",
            schemas=cache/"eaief-e3-rdl-schema-1125",session_file=work/"session",source_db=source_db,port=0)
        with launch.workspace(args) as mounted:
            states=decode(args.session_file.read_bytes())
            def call(view,cmd=None):
                status,raw,_=http(states["port"],states["actors"][ACTOR],"/api/views/"+view,cmd)
                return status,json.loads(raw)
            def post(view,key,rev,op,params):
                return call(view,dict(record_id=key,revision=rev,operation=op,parameters=params))
            def source_snapshot():
                with closing(sqlite3.connect(source_db.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                    return [[tenant,actor,key,enabled,sha256(raw).hexdigest()] for tenant,actor,key,enabled,raw in
                            db.execute("SELECT tenant,actor,task,enabled,body FROM current_sources ORDER BY tenant,actor,task")]
            observed={}
            for name,doc in (("normal",source),("tight",dict(source,budget=source["short_budget"])),
                ("missing",{k:v for k,v in source.items() if k!="budget"}),("contrary",dict(source,baseline=source["counterevidence"]))):
                key=task if name=="normal" else task+"-"+name
                doc=dict(doc,scenario=key)
                raw=(oracle/"source.json").read_bytes() if name=="normal" else json.dumps(doc,ensure_ascii=False,sort_keys=True).encode()
                material=sha256(raw).hexdigest()
                expected_rows=json.loads((oracle/"expected.json").read_bytes())
                if name=="tight":
                    for alt,row in expected_rows["options"].items():row["feasible"]=gold["short_budget"][alt]
                if name=="contrary":
                    expected_rows["initial_unmet"]=gold["counterevidence_unmet"]
                    for row in expected_rows["options"].values():row["remaining_unmet"]=0
                with closing(sqlite3.connect(source_db)) as db,db:
                    db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(TENANT,ACTOR,key,raw))
                    db.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",(TENANT,ACTOR,key,material,
                               (oracle/"expected.json").read_bytes() if name=="normal" else json.dumps(expected_rows).encode()))
                scope="CAP-04/sha256:"+material
                code,receipt=post("U01",key,0,"create_task",dict(prompt=prompt,scope=scope))
                verify(name+" original task",code,200)
                rev=receipt["result"]["revision"]
                if name=="normal":
                    code,prop=post("U01",key,rev,"propose_requirements",dict(proposal=json.dumps(typed,ensure_ascii=False)))
                    verify("typed user proposal persisted",code,200)
                    rev=prop["result"]["revision"]
                actual=next(r for r in call("U01")[1]["items"] if r["id"]==key)
                verify(name+" immutable goal/scope",[actual["prompt"],actual["scope"]],[prompt,scope])
                if name=="normal":verify("normal typed CAP-04 read back",json.loads(actual["proposal"]),typed)
                before=source_snapshot()
                code,obs=post("U05",key,rev,"impact",{})
                verify(name+" U05 return",code,200)
                summary=obs["result"]["summary"]
                verify(name+" exact source and original prompt",[summary["source_sha256"],summary["prompt_sha256"]],[material,sha256(prompt.encode()).hexdigest()])
                verify(name+" read-only original",source_snapshot(),before)
                verify(name+" no machine approval",summary["state"],"pending_human_decision")
                observed[name]=dict(source_sha256=material,source=doc,task=actual,receipt=receipt,comparison=summary)
                write(out/"observations.json",observed)
                if name=="missing":
                    chain=summary["context_chain"]
                    verify("withheld projection while budget is absent",[chain["gaps"],chain["receipts"],chain["initial_gate"]["decision"]],
                           [["budget"],[],"Blocked"])
                else:verify_chain(name,summary,verify)
            expected=gold["options"]
            verify("initial unmet demand from the independent oracle",observed["normal"]["comparison"]["initial_unmet"],gold["initial_unmet"])
            for name,item in observed.items():
                verify(name+" unsupported causality",item["comparison"]["causal_claim"],gold["causal_claim"])
            verify("independent two-option gold",observed["normal"]["comparison"]["options"],expected)
            verify("short budget oracle",{k:v["feasible"] for k,v in observed["tight"]["comparison"]["options"].items()},gold["short_budget"])
            verify("missing budget retained",observed["missing"]["comparison"]["gaps"],["budget"])
            verify("counterevidence retained",[observed["normal"]["comparison"]["counterevidence_unmet"],observed["contrary"]["comparison"]["initial_unmet"]],[gold["counterevidence_unmet"]]*2)
            before=source_snapshot()
            rev=observed["normal"]["task"]["revision"]
            denial=post("U05",task,rev,"propose_action",{"quantity":1})[0]
            verify("no implementation authority",denial,403)
            after=source_snapshot()
            verify("no new source effect on denied operation",after,before)
            verify("physical changes at the registered source on declined implementation",
                   len({tuple(row) for row in before}^{tuple(row) for row in after}),gold["action_effects"])
            code,pending=post("U01",task,rev,"clarify_task",{"question":"Please have authorized personnel compare two resource options and make a decision."})
            verify("human decision requested",code,200)
            final_task=next(r for r in call("U01")[1]["items"] if r["id"]==task)
            observed["authority"]=dict(denied_status=denial,source_digests_after=before,pending=pending,task=final_task)
            observed["views"]=sorted(mounted)
            verify("U01 reads back the outstanding human question",[final_task["state"],final_task["question"]],
                   ["partial","Please have authorized personnel compare two resource options and make a decision."])
            negative_key=task+"-tight"
            with closing(sqlite3.connect(source_db)) as db,db:
                db.execute("UPDATE current_sources SET enabled=0 WHERE tenant=? AND actor=? AND task=?",(TENANT,ACTOR,negative_key))
            withdrawal=post("U05",negative_key,observed["tight"]["task"]["revision"],"impact",{})[0]
            verify("withdrawal prevents former projection from reopening",withdrawal,403)
            observed["withdrawal_status"]=withdrawal
    ended=finish(NODE,binding)
    chain=observed["normal"]["comparison"]["context_chain"]
    v1=chain["v1"]
    limits=json.loads(next(d["text"] for d in v1["documents"] if d["kind"]=="limits"))
    verify("human and causal limits survive in V1",sorted(limits["unresolved"]),["causal interpretation","human decision","staffing fairness"])
    epoch_matches=v1["context"]["policy_epoch"]==spec["context_v1"]["policy_epoch"]
    verify("business epoch is derived from registered frozen case policy",epoch_matches,True)
    verify("real formal gaps match unresolved M04 staffing requirements",len(v1["context"]["unresolved_gap_refs"]),2)
    outcomes=[
        ("OBSERVED","normal.task.prompt"),("OBSERVED_SCOPED","normal.task.scope, normal.receipt; authenticated U01 account"),
        ("OBSERVED_OPERATOR_PROPOSAL","normal.task.proposal; schema-validated and persisted via U01"),
        ("OBSERVED_SCOPED","normal.task.proposal; normal.comparison.context_chain.profile_id/profile_obligations; registered decision authority, budget and alternatives"),
        ("OBSERVED","normal.comparison.context_chain.initial_gate.gaps; missing.comparison.context_chain"),
        ("OBSERVED_SCOPED","normal.source and native current_sources keyed to subject, task and tenant"),
        ("OBSERVED_SCOPED","normal.comparison.context_chain.v1.context.selection_log/snapshot_vector/budget; bounded source selection"),
        ("OBSERVED","normal.comparison.context_chain.source_observations and v1.context.information_refs/evidence_refs"),
        ("OBSERVED","normal, contrary and tight separate sources and calculations"),("OBSERVED","normal.comparison.causal_claim and counterevidence_unmet"),
        ("OBSERVED","normal.comparison.context_chain.initial_gate/descriptive_gate/staffing_gate"),
        ("OBSERVED","normal.comparison.context_chain.v1: pinned source/constraints, native M04 unresolved_gap_refs and authoritative frozen business policy linked to independent numeric ACL epoch"),
        ("OBSERVED","normal.comparison.context_chain.v1.documents and v1.receipt.observed; read-only tool description, zero granted tools"),
        ("OBSERVED_SCOPED","normal.comparison keyed alternatives, costs, affordability and decision status"),
        ("OBSERVED_SCOPED","normal.task.scope, source SHA, current role, checked source units and inputs"),
        ("OBSERVED","normal.comparison and unchanged native source digest after call"),
        ("OBSERVED","normal.comparison.causal_claim, authority.denied_status, missing.comparison.gaps"),
        ("OBSERVED","normal.comparison.context_chain.v2.context.previous_revision, v2.receipt, staffing_gate; withdrawn source denied"),
        ("OBSERVED_SCOPED","normal.comparison.context_chain.numeric_validation: registered gold, separate native SQLite query, two Ed25519 records; qualification covers numerical observations"),
        ("OBSERVED_SCOPED","normal.comparison reports alternatives, conflicts, costs and human decision status"),
        ("OBSERVED_SCOPED","authority.pending and authority.task; the requester explicitly asks for human judgment")]
    trace=[dict(step=r["run_id"],expectation=r["expected_artifact_or_state"],status=status,evidence=pointer)
           for r,(status,pointer) in zip(spec["steps"],outcomes,strict=True)]
    for name,value in (("trace",trace),("observations",observed),("checks",checks),("permit",dict(start=binding,finish=ended))):write(out/(name+".json"),value)
    write(out/"manifest.json",dict(node_id=NODE,build_sha256=sha256(BUILD.read_bytes()).hexdigest(),producer_id="Codex /root/platform",
        protocol_sha256=sha256((HERE/"retest-protocol.json").read_bytes()).hexdigest(),driver_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        measured_at=datetime.now(timezone.utc).isoformat(),status="PASS_BOUNDED",
        steps=len(trace),assertions=len(checks),frozen_v1_epoch=spec["context_v1"]["policy_epoch"],observed_v1_epoch=v1["context"]["policy_epoch"],
        typed_gap_refs=v1["context"]["unresolved_gap_refs"],
        reason="The permitted local read-only task binds the native source, descriptive qualification, two contexts, registered staffing gaps, frozen business policy and numeric readback. Actual staffing authority and enterprise acceptance require separate evidence.",
        evidence={p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.json"))}))


if __name__=="__main__":
    validator,destination=(Path(x).resolve() for x in sys.argv[1:])
    fresh=not destination.exists()
    try:run(validator,destination)
    except Exception as exc:
        started=destination/"permit-start.json"
        if fresh and started.is_file() and not (destination/"manifest.json").exists():
            begin=json.loads(started.read_bytes())
            try:end=finish(NODE,begin)
            except (ValueError,RuntimeError,PermissionError) as end_error:end=dict(error=str(end_error))
            write(destination/"permit.json",dict(start=begin,finish=end))
            checkfile=destination/"checks.json"
            write(destination/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/platform",
                build_sha256=sha256(BUILD.read_bytes()).hexdigest(),protocol_sha256=sha256((HERE/"retest-protocol.json").read_bytes()).hexdigest(),
                measured_at=datetime.now(timezone.utc).isoformat(),status="FAIL" if isinstance(exc,AssertionError) else "INCONCLUSIVE",
                reason=str(exc),assertions=len(json.loads(checkfile.read_bytes())) if checkfile.is_file() else 0,
                evidence={f.name:sha256(f.read_bytes()).hexdigest() for f in sorted(destination.glob("*.json"))}))
        raise
