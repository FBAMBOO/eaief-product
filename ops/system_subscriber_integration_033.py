"""Exercise ordinary subscribers and sender restart on the exact sealed integrated 033 package."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_subscriber_audit_component as component
from system_source_acceptance import now,read,ref,save
from system_subscription_withdrawal_031 import trial

AREA=trial.BASE/"remediation-033/subscriber"
PACKAGE=trial.BASE/"release-033/candidate/EAIEF-REF.zip"
RESTART=trial.ROOT/"tests/reference_revision/subscription_restart.py"
CHOICES="src/eaief/context/choices.py"


def observe(home,validator,folder):
    source=str(home/CHOICES)
    calls={}
    def sample(frame,event,arg):
        if event=="call" and frame.f_code.co_filename==source:
            name=frame.f_code.co_qualname
            calls[name]=calls.get(name,0)+1
    sys.setprofile(sample)
    try:
        component.execute(home,validator,folder)
    finally:
        sys.setprofile(None)
    imports={}
    for module in tuple(sys.modules.values()):
        filename=getattr(module,"__file__",None)
        if filename:
            path=Path(filename).resolve()
            if path.is_relative_to(home) and path.is_file():
                imports[path.relative_to(home).as_posix()]=component.digest(path.read_bytes())
    save(folder/"imports.json",dict(loaded=imports,choice_module_python_calls=calls))


def run():
    assert ref(PACKAGE)["sha256"]=="4e09921ccb0b57b4727b625a3064391279728580ae199f00dedadd1865b47cbd"
    previous=sorted(AREA.glob("attempt-*/end.json"))
    if previous and read(previous[-1])["code"]==0:
        print(ref(previous[-1]))
        return
    folder=AREA/("attempt-%03d"%(len(list(AREA.glob("attempt-*")))+1))
    folder.mkdir(parents=True)
    prior=component.BASE/"attempt-001/protocol.json"
    spec=read(prior)
    with ZipFile(PACKAGE) as z:
        source=z.read(component.MEMBER)
    spec.update(driver=ref(Path(__file__).resolve()),candidate=ref(PACKAGE),build=ref(PACKAGE.with_name("build.json")),registered_at=now(),
        component_protocol=ref(prior),component_package=ref(component.PACKAGE),component_driver=ref(Path(component.__file__).resolve()),
        parent_evidence={k:ref(component.BASE.parent/"review"/(k+".json")) for k in
                         ("subscriber-audit-component","subscriber-cancellation-overlap","subscriber-component-restart")},
        restart_driver=ref(RESTART),source=dict(member=component.MEMBER,sha256=component.digest(source),markers=component.markers(source)),
        previous_attempts=[ref(p) for p in previous],
        plan="Repeat 404 ordinary native calls and the two interrupted sender cases against the staged 033 product. Capture imported staged modules, check all archive differences and references before reusing observations from identical component logic. Previous-window results remain separately attributed.")
    reg=folder/"protocol.json"
    save(reg,spec)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=PACKAGE
    def run_case(name):
        with TemporaryDirectory(prefix="s033-"+name+"-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve(); candidate_env.stage(home,"trial")
            if name=="api":
                args=[Path(__file__).resolve(),"worker",home,sys.executable,folder]
            else:
                script=home/"tests/reference_revision/subscription_restart.py"
                shutil.copyfile(RESTART,script)
                args=[script,folder/"restart",sys.executable,PACKAGE]
            t0=now()
            p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",*args],cwd=home,capture_output=True,timeout=1500)
            (folder/(name+".log")).write_bytes(p.stdout+p.stderr)
            return dict(name=name,started_at=t0,ended_at=now(),code=p.returncode)
    start=now()
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(run_case,["api","restart"]))
    code=int(any(r["code"]!=0 for r in result))
    save(folder/"end.json",dict(candidate=ref(PACKAGE),registration=ref(reg),started_at=start,ended_at=now(),code=code,runs=result,
         raw=[ref(p) for p in sorted(folder.rglob("*")) if p.is_file() and p!=reg]))
    print(ref(folder/"end.json"))
    if code:
        raise RuntimeError(result)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        observe(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:
        run()
