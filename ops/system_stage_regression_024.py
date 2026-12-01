"""Run the registered gate truth tables and role/budget recovery checks on release 024."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_gate_findings as gates
import system_evaluation_f14_roles as roles
from system_dispatch import frozen_file, encoded
from reference_dispatch import ref, read

old=gates.OUT
base=old.parents[2]/"release-024"
output=base/"stage-findings/run-001"


def run():
    output.mkdir(parents=True,exist_ok=True)
    gate,phase=output/"gates",output/"roles"
    gate.mkdir(exist_ok=True)
    phase.mkdir(exist_ok=True)
    package=base/"candidate/EAIEF-REF.zip"
    plan=ref(old/"registration.json")
    source=read(plan)
    ledger=read(ref(base.parent/"dispatch/current.json"))["ledger"]
    book=read(ledger)["nodes"]
    assert all(not book[k]["waiting_on"] and book["S-SCOPE-"+k]["state"]=="AUTO_ADMITTED" for k in gates.KEYS)
    if (output/"end.json").exists():
        assert read(ref(output/"end.json"))["exit"]==[0,0]
        return
    oracle=frozen_file(gate/"oracle.json",(old/"oracle.json").read_bytes())
    assert oracle["sha256"]==source["oracle"]["sha256"]
    reg=frozen_file(output/"protocol.json",encoded(dict(revision="CR-F2-005",registered_at=gates.f.now(),ledger=ledger,
        candidate=ref(package),nodes=gates.KEYS,gate_plan=plan,role_plan=ref(old.parent/"roles-002/registration.json"),
        oracle=oracle,runner=ref(Path(__file__).resolve()),workers=[ref(Path(m.__file__).resolve()) for m in (gates,roles)])))
    started=gates.f.now()
    with TemporaryDirectory(prefix="eaief-stages-024-") as tmp:
        home=Path(tmp).resolve()
        gates.f.candidate_env.CANDIDATE=package
        gates.f.candidate_env.stage(home,"trial")
        codes=[]
        for group in ("gates","roles"):
            proc=subprocess.run([gates.f.SERVICE,"-I","-B","-X","utf8",__file__,group,home],cwd=home,capture_output=True)
            (output/group/"run.log").write_bytes(proc.stdout+proc.stderr)
            codes.append(proc.returncode)
    frozen_file(output/"end.json",encoded(dict(registration=reg,candidate=ref(package),started_at=started,ended_at=gates.f.now(),
        exit=codes,raw=[ref(f) for folder in (gate,phase) for f in sorted(folder.rglob("*")) if f.is_file()])))
    assert codes==[0,0]


if __name__=="__main__":
    if len(sys.argv)==3:
        gates.OUT=output/"gates"
        roles.OUT=output/"roles"
        (gates.evaluate if sys.argv[1]=="gates" else roles.exercise)(Path(sys.argv[2]))
    else:
        run()
