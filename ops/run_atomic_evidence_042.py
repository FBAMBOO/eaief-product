"""Register the 042 reference overlay and run its known identity development panel in the 036 host."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_identity_transfer_040 import engine
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042"
IDENTITY=OUT.parent/"remediation-040/identity-transfer"
ORDER=OUT.parent/"remediation-040/order-capability"
PREVIOUS=OUT.parent/"remediation-041/identity-14b"
SELF=Path(__file__).resolve()


def protocol():
    struct=ref(AREA/"structure.json")
    old=read(IDENTITY/"blind-native-036/registration.json");stock=old["candidates"]["036"]
    subject=old["descriptor"];assert read(checked(subject))["candidate"]==stock
    path=AREA/"protocol.json"
    if not path.exists():assert not (AREA/"start.json").exists()
    return immutable(path,dict(registered=read(path)["registered"] if path.exists() else engine.now(),
        candidate_module=ref(SELF.with_name("atomic_evidence_042.py")),projected_symbol="eaief.context.choices.fit_choice_prompt",
        stock_package=stock,subject=subject,original_host_adapter=read(checked(subject))["adapter"],structure=struct,
        historical_identity_end=ref(IDENTITY/"blind-native-036/end.json"),historical_identity_grade=ref(IDENTITY/"review/identity-case-review.json"),
        historical_original_end=ref(ORDER/"gate/end.json"),historical_original_grade=ref(ORDER/"review/overall-gate.json"),
        worker=read(OUT.parent/"remediation-041/identity-regression/registration.json")["generated_worker"],
        public=old["public"],source=old["source"],inputs_program=ref(SELF.with_name("verify_atomic_inputs_042.py")),
        formal_original_checker=ref(SELF.with_name("verify_atomic_original_042.py")),scorer=ref(SELF.with_name("verify_atomic_gate_042.py")),
        driver=ref(SELF),fresh_commitment=ref(AREA/"transfer/panel/commitment.json"),prerequisite=ref(PREVIOUS/"protocol.json"),defer_until=(PREVIOUS/"review.json").relative_to(OUT.parents[3]).as_posix(),
        normal_original="Reopen all 288 historical authorized request inputs through the frozen package fit function and candidate; reuse the existing native response only if the same-key complete request, seed, options, native controls, source and weight coincide, and recompute the frozen original 24-task bootstrap.",
        development="All 288 historical 040 identity decision keys (24 cases, both budgets, both arms, full rotations) will newly execute on the single 7B 036 product host with the frozen additive source overlay. Only approved source reads and owner grant withdrawal.",
        promotion="Both original budget gates and both known identity budget gates must have 95% bootstrap lower bound >= -0.05; use their original 24-task or six-family unit, 10000 draws and seed 9246. Each of the six identity families in each budget must also answer both opposite premises correctly on at least one shared option rotation. Independent unexposed transfer remains mandatory for further qualification."))


def worker(home):
    from atomic_evidence_042 import install
    from system_capability_gate_037 import bind_host
    reg=read(AREA/"registration.json");plan=read(checked(reg["protocol"]))
    assert reg["candidates"]["036"]==plan["stock_package"] and plan["candidate_module"]==ref(SELF.with_name("atomic_evidence_042.py"))
    resource=AREA/"resources";resource.mkdir(exist_ok=True)
    bind_host(home,resource)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief.context.choices as choices
    assert Path(choices.__file__).resolve()==home/"src/eaief/context/choices.py"
    install(choices)
    def protect(event,args):
        if event=="open" and isinstance(args[0],str) and "independent-oracles" in Path(args[0]).parts:
            raise PermissionError("The inference process uses only staged public material")
    sys.addaudithook(protect)
    keys={(q["id"],m,a,s) for q in read(home/"public.json") for m in ("fixed","free") for a in ("D_full","baseline") for s in (42,43,44)}
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    scope={**vars(engine),"RUN":AREA,"PANEL":IDENTITY/"blind","changed":keys}
    raw=checked(plan["worker"]);exec(compile(raw.read_bytes(),str(raw),"exec"),scope);scope["worker"](home,"036",0)


def active():
    import psutil
    return any((p.info["name"] or "").casefold()=="llama-server.exe" for p in psutil.process_iter(["name"]))


def run(wait=False):
    design=protocol();p=read(checked(design));native=AREA/"end.json"
    if native.exists():return ref(native)
    if wait:
        while not (PREVIOUS/"review.json").exists() or active():time.sleep(15)
    previous=ref(PREVIOUS/"review.json");prev=read(checked(previous));checked(prev["native"]);assert prev["protocol"]==p["prerequisite"]
    inputs=ref(AREA/"input-review.json");original=ref(AREA/"original-review.json")
    assert read(checked(inputs))["protocol"]==read(checked(original))["protocol"]==design
    if active():raise RuntimeError("Another native receiver is active")
    path=AREA/"registration.json"
    reg=immutable(path,dict(registered_at=read(path)["registered_at"] if path.exists() else engine.now(),
        protocol=design,inputs=inputs,original=original,predecessor=previous,public=p["public"],source=p["source"],
        candidates={"036":p["stock_package"]},descriptor=p["subject"],weights=read(checked(p["subject"]))["assets"]["weights"]))
    out=AREA/"036";out.mkdir(exist_ok=True)
    start=AREA/"start.json";immutable(start,dict(registration=reg,started=read(start)["started"] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix="eaief-042-identity-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(p["stock_package"]);engine.candidate_env.stage(home,"trial")
        shutil.copyfile(checked(p["public"]),home/"public.json");shutil.copyfile(checked(p["source"]),home/"records.sqlite")
        with (AREA/"native.log").open("ab") as f:subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=engine.TEMP,stdout=f,stderr=f,check=True)
    raw=out/"lane-0.sqlite"
    with closing(sqlite3.connect(raw.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:assert db.execute("select count(*) from cells").fetchone()==(288,)
    return immutable(native,dict(registration=reg,started=ref(start),sealed_at=engine.now(),raw=ref(raw),
        resources=[ref(f) for f in sorted((AREA/"resources").glob("resources-*.json"))],n=288))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]).resolve())
    elif sys.argv[1:]==["register"]:print(protocol())
    else:print(run(sys.argv[1:]==["wait"]))
