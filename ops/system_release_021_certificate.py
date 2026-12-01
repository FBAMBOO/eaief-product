"""Certify the reference package's native audit expiry, restore and both deployment entry points."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_audit_retention import ROOT,BASE,OLD,PREV,NEW,PKG,SQL,MODULE
from system_release_021 import HISTORY
from system_source_acceptance import ref,read,save,now
from system_trace_release import SERVICE

SELF=Path(__file__).resolve()
def modes():
    out=NEW/"compatibility";out.mkdir()
    save(out/"protocol.json",dict(registered_at=now(),candidate=ref(PKG),runner=ref(SELF),expected="Cold-start current and reviewed workspace modes independently with correct source files and byte-exact original audit DDL in the reviewed component lock."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="audit021-") as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial");codes={}
        for name in ("current","reviewed"):
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"mode",home,name,out],cwd=ROOT,capture_output=True,timeout=90)
            (out/(name+".log")).write_bytes(p.stdout+p.stderr);codes[name]=p.returncode
    save(out/"execution.json",dict(candidate=ref(PKG),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit_codes=codes,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not any(codes.values())

def certificate():
    out=NEW;impact=read(out/"impact.json");build=read(PKG.with_name("build.json"));comp=out/"compatibility/execution.json"
    assert impact["candidate"]==ref(PKG) and impact["parent"]==ref(PREV) and build["candidate_sha256"]==ref(PKG)["sha256"]
    with ZipFile(PREV) as parent,ZipFile(PKG) as z:
        assert z.read(HISTORY)==parent.read(SQL) and z.read("src/eaief/audit/__init__.py")==parent.read("src/eaief/audit/__init__.py")
        assert [m for m in parent.namelist() if m.endswith(".py") and b"001_transactional_events.sql" in parent.read(m)]==["tests/agent/workflow_fixture.py","tests/workflow/short_worker.py"]
    study=out/"audit-retention/run-001";r=read(study/"execution.json");assert r["candidate"]==ref(PKG) and r["passed"] and r["criteria"]==44
    assert read(comp)["candidate"]==ref(PKG) and not any(read(comp)["exit_codes"].values())
    inst=[]
    for variant in ("registered","isolated"):
        name="installation/021/"+variant+"/complete.json";p=out/name;d=read(p);a=read(p.parent/"after-close.json")
        assert d["release"]=="021" and d["clean_install_removed"] and a["exit"]==0 and a["all_service_processes_exited"] and a["stderr_bytes"]==0
        assert read(p.parent/"installation.json")["candidate_sha256"]==ref(PKG)["sha256"]
        inst.append(ref(p))
    save(out/"result.json",dict(issued_at=now(),revision="CR-F2-005",candidate=ref(PKG),parent=ref(PREV),build=ref(PKG.with_name("build.json")),
        comparison=ref(out/"impact.json"),installed=inst,install=inst,compatibility=ref(comp),audit_retention=ref(study/"execution.json"),
        original_020_gap=ref(OLD/"audit-expiry/run-001/execution.json"),source_diff=dict(paths=impact["changed"],predecessor_ddl=HISTORY,
            audit_port="src/eaief/audit/__init__.py unchanged",affected="Native audit installation and any workflow provisioning the PostgreSQL audit tables, plus workspace component loading. Authenticated reads are scoped by native source and tenant. Each prospective event freezes its source policy at insertion. Old records with no trusted cutoff keep their payload restricted until bound to an independent original recording time."),
        scope="Isolated synthetic audit payloads and versioned native receipt metadata. Old backups require the current audit schema before opening source access, and an authentic original timestamp for any pre-policy payload. Backup standard covers a real PostgreSQL restore, active independent receipt, native visibility and physical compaction.",
        compiler=ref(SELF)))
if __name__=="__main__":
    if sys.argv[1]=="modes":modes()
    elif sys.argv[1]=="mode":
        import system_release_018_compat as compat
        compat.PKG=PKG;compat.modules(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:certificate()

