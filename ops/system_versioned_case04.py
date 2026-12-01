"""Run the sealed 144 resource-case observations against the current nine-view authenticated host."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

SELF=Path(__file__).resolve()
NODE="W12-T08"
CASE_PATH=Path("integrations/20261126/W12-T08-context-v2")
CASEROOT=ROOT/CASE_PATH
DRIVER=CASEROOT/"retest.py"
PROTOCOL=CASEROOT/"retest-protocol.json"
KNOWN_DRIVER="de2ad424f5e1220d3c92da75db22f87d8c1c0a60f1c118b41bed657ec58215b2"


def current_driver():
    assert ref(DRIVER)["sha256"]==KNOWN_DRIVER
    source=DRIVER.read_text("utf-8")
    a=source.index("    if \"build\" not in inspect.signature(start).parameters:")
    b=source.index("    from observations import verify_chain",a)
    source=source[:a]+'''    import runpy
    binding=start(NODE)
    api=runpy.run_path(str(ROOT/"integrations/20261130/context-inspector/workspace.py"))
    api["check_base"]()
'''+source[b:]
    a=source.index('        source_db=work/"source.sqlite"')
    b=source.index("            def call(view,cmd=None):",a)
    source=source[:a]+'''        paths=api["defaults"]()
        paths["validator_python"]=validator
        with api["running"](work,paths) as (states,source_db,space,_):
            mounted=space.views
'''+source[b:]
    return source.replace('producer_id="Codex /root/platform"','producer_id="EAIEF automated resource regression"').replace(
        'build_sha256=sha256(BUILD.read_bytes()).hexdigest()','component_manifest_sha256=sha256(BUILD.read_bytes()).hexdigest(),candidate=binding["candidate"]',1)


def run(ver,attempt):
    base,pkg=paths(ver);subject=ref(pkg)
    ledger_ref=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/ledger_ref["path"])
    assert ledger["reference_candidate"]==subject and not ledger["nodes"][NODE]["waiting_on"]
    scope=ledger["nodes"]["S-SCOPE-"+NODE];assert scope["state"]=="AUTO_ADMITTED"
    out=base/"resource-case"/attempt;out.mkdir(parents=True)
    original=read(PROTOCOL);required=original["frozen_inputs"]|original["support"]
    assert original["driver_sha256"]==KNOWN_DRIVER and original["manifest_sha256"]==ref(CASEROOT/"build.json")["sha256"]
    assert all(ref(ROOT/key)["sha256"]==digest for key,digest in required.items())
    saved_driver=out/"case04-current.py";saved_driver.write_bytes(current_driver().encode("utf-8"))
    c=datetime.now(timezone.utc);plan=out/"registration.json"
    save(plan,dict(revision="CR-F2-005",candidate=subject,registered_at=c.isoformat(),until=(c+timedelta(minutes=30)).isoformat(),
        ledger=ledger_ref,nodes=[NODE],scopes={NODE:scope["receipt"]},runner=ref(SELF),driver=ref(saved_driver),original_driver=ref(DRIVER),
        reused_protocol=ref(PROTOCOL),original_required=required,guard=ref(ROOT/"ops/system_test_permit.py"),
        expected="All 144 original predicates and the original 21-step trace. Current nine-view host U01/U05 on the candidate, native source observations and signed keyed calculations, declined unauthorized staffing and revoked source. Original capture started eight historical views."))
    begin=now();temp=Path(gettempdir()).resolve()
    with TemporaryDirectory(prefix="resource-case-",ignore_cleanup_errors=True) as dir_name:
        home=Path(dir_name).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for rel in (*required,PROTOCOL.relative_to(ROOT)):
            dest=home/rel;origin=ROOT/rel
            if not dest.is_file():dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(origin.read_bytes())
            assert dest.read_bytes()==origin.read_bytes()
        driver=home/CASE_PATH/"current-case04.py";driver.write_bytes(saved_driver.read_bytes())
        guard=home/"tests/system/permit_guard.py";guard.parent.mkdir(parents=True,exist_ok=True);guard.write_bytes((ROOT/"ops/system_test_permit.py").read_bytes())
        cfg={**os.environ,"TEMP":str(temp),"TMP":str(temp),"EAIEF_TEST_REGISTRATION":str(plan),"EAIEF_TEST_REPOSITORY":str(ROOT)}
        result=subprocess.run([SERVICE,"-I","-B","-X","utf8",driver,Path(sys.executable),out/"raw"],env=cfg,cwd=home,capture_output=True,timeout=900)
        (out/"process.log").write_bytes(result.stdout+result.stderr)
    save(out/"execution.json",dict(candidate=subject,registration=ref(plan),started_at=begin,ended_at=now(),exit=result.returncode,
        raw=[ref(p) for p in sorted((out/"raw").rglob("*")) if p.is_file()],process_log=ref(out/"process.log")))
    assert result.returncode==0,result.returncode


if __name__=="__main__":run(*sys.argv[1:])

