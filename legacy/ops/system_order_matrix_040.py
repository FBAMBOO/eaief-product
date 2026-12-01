"""Automatically qualify and, only after all 036/7B gates pass, run the 12 remaining decision arms."""
from contextlib import closing,contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from hashlib import sha256

sys.path.insert(0,str(Path(__file__).resolve().parent))
from preflight_order_matrix_040 import AREA,ASSET,HERE,PREFLIGHT,TASKS,TRIAL,ZIP,cap
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()


def require(value,detail):
    if not value:raise PermissionError(detail)


def gates():
    """Return subject-bound evidence for the admission ticket. All four budget comparisons are required."""
    subject=ref(ASSET);candidate=ref(ZIP);model=read(checked(subject))["assets"]["weights"]
    anchor=ref(HERE/"protocol.json")
    locations={"preflight":HERE/"design-review.json","development":AREA/"development/review.json",
               "original":AREA/"review/overall-gate.json","fresh":AREA/"transfer/review/blind-fresh.json"}
    if locations["development"].exists():
        measured=read(locations["development"])
        require(measured["subject"]==subject and measured["candidate"]==candidate and measured["eligible"] and
                all(measured["criteria"].values()),"036/7B development did not pass: "+
                ", ".join(k for k,v in measured["criteria"].items() if not v))
    pending=[name for name,p in locations.items() if not p.exists()]
    require(not pending,"Missing independent qualification evidence: "+", ".join(pending))
    pins={k:ref(p) for k,p in locations.items()}
    design,dev,original,fresh=[read(checked(pins[k])) for k in ("preflight","development","original","fresh")]
    require(design["protocol"]==anchor and design["subject"]==subject and design["candidate"]==candidate and
            design["keys"]==2016 and design["language_model_calls"]==0 and design["program"]==ref(SELF.with_name("verify_order_matrix_preflight_040.py")),
            "The complete current 036 matrix input validation is required")
    require(dev["subject"]==subject and dev["candidate"]==candidate and dev["weights"]==model and dev["eligible"] is True and
            all(dev["criteria"].values()) and dev["program"]==ref(SELF.with_name("verify_order_development_040.py")),
            "036/7B independent development screen did not pass")
    require(original["candidate"]==candidate and original["model_sha256"]==model and original["descriptor"]==subject and
            original["method_scope"]=="QUALIFICATION" and original["development_eligible"] and original["eligible_for_formal_handoff"] and
            original["all_noninferior"] and original["margin"]==-.05 and original["program"]==ref(SELF.with_name("verify_order_capability_gate_040.py")),
            "Two original qualification budgets must pass on this subject")
    require(read(checked(original["registration"]))["development"]==pins["development"] and
            original["sealed"]==ref(AREA/"gate/end.json"),"Original source window mismatch")
    require(fresh["track"]=="order-capability" and fresh["versions"]==["036"] and fresh["weights"]==model and
            fresh["all_noninferior"] and fresh["program"]==ref(SELF.with_name("verify_order_transfer_040.py")) and
            fresh["commitment"]==ref(AREA/"transfer/blind/commitment.json"),"The distinct 036 qualification holdout must pass")
    enrolled=read(checked(fresh["registrations"]["036"]));seal=read(checked(fresh["observations"]["036"]))
    require(enrolled["admission"]==pins["development"] and enrolled["descriptor"]==subject and enrolled["candidates"]=={"036":candidate} and
            seal["registration"]==fresh["registrations"]["036"] and read(checked(seal["versions"]["036"]))["candidate"]==candidate,
            "Blind receiver, admission or archive mismatch")
    release=read(checked(fresh["oracle_release"]))
    fidelity=fresh["fidelity"]["036"]
    require(release["opened_at"]>=seal["sealed_at"] and release["commitment"]==fresh["commitment"] and
            fidelity["exact_input_utf8"]==fidelity["withdrawals_without_new_send"]==288 and
            fidelity["sent"]==fresh["costs"]["036"]["sent"] and 0<fidelity["sent"]<=288,
            "Qualification holdout fidelity or oracle seal mismatch")
    for mode in ("fixed","free"):
        original_scores=original["regimes"][mode]
        blind_scores=fresh["comparisons"][mode]["contrasts"]["036_retrieval"]
        require(len(original_scores["keys"])==144 and original_scores["noninferior"] and original_scores["paired_ci95"][0]>=-.05 and
                blind_scores["noninferior"] and blind_scores["ci95"][0]>=-.05,"Failed registered paired lower bound in "+mode)
    ledger=read(cap.trial.BASE/"dispatch/current.json")["ledger"];state=read(checked(ledger))
    require(all(state["nodes"]["ENTRY-I-"+scope]["state"]=="AUTO_ADMITTED" and
                state["nodes"]["ENTRY-I-"+scope]["requires_run_registration"] for scope in ("MODEL","EVALUATION")),
            "Both independently registered model and evaluation entries must be active")
    return pins,ledger


def status():
    """Expose sealed diagnostic evidence separately from the registered qualification holdout."""
    sources={"input_preflight":HERE/"design-review.json","development":AREA/"development/review.json",
             "original":AREA/"review/overall-gate.json","qualification_blind":AREA/"transfer/review/blind-fresh.json",
             "independent_diagnostic_blind":AREA.parent/"identity-transfer/review/identity-case-review.json"}
    observed={k:ref(v) if v.exists() else None for k,v in sources.items()}
    result=dict(candidate=ref(ZIP),subject=ref(ASSET),observed=observed)
    if observed["development"]:
        result["development_conditions"]=read(checked(observed["development"]))["criteria"]
    if observed["original"]:
        result["original_scope"]=read(checked(observed["original"]))["method_scope"]
    try:
        gates();result["matrix_status"]="ELIGIBLE"
    except PermissionError as exc:
        result.update(matrix_status="HOLD",reason=str(exc))
    return result


def admit():
    proofs,ledger=gates()
    path=HERE/"qualification.json"
    if path.exists():ledger=read(path)["entry_ledger"]
    return immutable(path,dict(program=ref(SELF),subject=ref(ASSET),package=ref(ZIP),matrix_protocol=ref(HERE/"protocol.json"),
        matrix_quality_admitted=True,subqualification="PASS",entry_ledger=ledger,**proofs))


def register():
    proof=admit()
    plan=ref(HERE/"protocol.json");p=read(checked(plan));q=read(checked(proof))
    path=HERE/"registration.json"
    return immutable(path,dict(p,protocol=plan,driver=ref(SELF),qualification=proof,entry_ledger=q["entry_ledger"],
        primary_end=ref(AREA/"gate/end.json"),registered_at=read(path)["registered_at"] if path.exists() else TRIAL.stamp(),
        matrix_scorer=ref(SELF.with_name("verify_order_matrix_results_040.py"))))


@contextmanager
def one_receiver():
    import msvcrt
    lock=HERE/"worker.lock"
    with lock.open("a+b") as f:
        if not f.tell():f.write(b"1");f.flush()
        f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        try:
            running=subprocess.run(["tasklist","/FI","IMAGENAME eq llama-server.exe","/FO","CSV","/NH"],capture_output=True,check=True)
            require(b"llama-server.exe" not in running.stdout.lower(),"Another local native model receiver is active")
            yield
        finally:
            f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def worker(mode,home,lane):
    require(mode in TASKS.MODES and lane in range(3),"Unknown matrix worker")
    q=admit();p=read(HERE/"registration.json")
    require(p["driver"]==ref(SELF) and p["candidate"]==ref(ZIP) and p["qualification"]==q,"Worker not enrolled on current passing object")
    with ZipFile(ZIP) as arc:
        for name,h in json.loads(arc.read("inventory.json")).items():
            require(sha256((home/name).read_bytes()).hexdigest()==h,"Unmatched staged signed-package member")
    source=read(PREFLIGHT/mode/f"lane-{lane}.json")
    allowed={(tuple(r["native_ids"]),r["seed"]) for r in source["keys"] if r["arm"] in p["fresh_arms"] and r["fits"]}
    with one_receiver():
        cap.DESCRIPTOR=ASSET
        ordinary=cap.bind_host(home,HERE/mode)
        import native_model
        class Measured(ordinary):
            @contextmanager
            def server(self,profile=None):
                with super().server(profile) as generate:
                    def checked_request(blob):
                        body=json.loads(blob)
                        require((tuple(body["prompt"]),body["seed"]) in allowed and body==dict(prompt=body["prompt"],seed=body["seed"],
                                temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2),
                                "Native inference input differs from the frozen, scope-bound matrix input")
                        return generate(blob)
                    yield checked_request
        native_model.LocalModel=Measured
        TASKS.AREA,TASKS.ZIP,TASKS.ARMS=HERE,ZIP,p["fresh_arms"]
        TASKS.worker(mode,home,lane)


def run():
    registration=register()
    p=read(checked(registration));primary=read(checked(p["primary_end"]))
    end=HERE/"end.json"
    if end.exists():
        previous=read(end)
        require(previous["registration"]==registration,"Different matrix already sealed")
        for branch in previous["regimes"].values():
            for links in branch.values():
                for pin in links:checked(pin)
        return ref(end)
    sys.path.insert(0,str(TRIAL.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    result={}
    with TemporaryDirectory(prefix="eaief-qualified-036-matrix-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        for mode in TASKS.MODES:
            folder=HERE/mode;folder.mkdir(exist_ok=True)
            for lane in range(3):
                with (folder/f"worker-{lane}.log").open("ab") as log:
                    subprocess.run([TRIAL.SERVICE,"-I","-B","-X","utf8",SELF,"worker",mode,home,str(lane)],cwd=home,
                                   stdout=log,stderr=log,check=True)
            pop={(t,a,s) for t in p["tasks"] for a in p["fresh_arms"] for s in p["seeds"]};seen=set()
            files=sorted(folder.glob("worker-*.sqlite"))
            for f in files:
                with closing(sqlite3.connect(f.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                    rows=set(db.execute("select task,variant,seed from cells"))
                    require(not seen & rows and db.execute("pragma integrity_check").fetchone()==("ok",),"Unusable worker rows")
                    seen.update(rows)
            require(seen==pop and len(files)==3,"Incomplete matrix denominator")
            old=primary["regimes"][mode]
            result[mode]=dict(fresh=[ref(f) for f in files],sources=[ref(folder/f"source-{i}.json") for i in range(3)],
                              primary=old["rows"],primary_sources=old["sources"])
    return immutable(end,dict(registration=registration,finished=TRIAL.stamp(),regimes=result))


if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    if sys.argv[1:2]==["worker"]:worker(sys.argv[2],Path(sys.argv[3]).resolve(),int(sys.argv[4]))
    elif sys.argv[1:]==["run"]:print(run())
    elif sys.argv[1:]==["admit"]:print(admit())
    else:print(json.dumps(status(),ensure_ascii=False))
