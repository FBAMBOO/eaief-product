"""Replay sealed 016-r2 quantity and engineering inputs and select both 018 workspace component families."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,ref,read,save
from system_trace_release import paths,SERVICE
import system_engineering_ac10 as engineering
import system_release_016 as quantity

RELEASE,PKG=paths("018")
SELF=Path(__file__).resolve()
OLD=BASE/"engineering/ac10/run-001"
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env


def modules(home,mode,out):
    path=home/"integrations/20261130/context-inspector/workspace.py"
    manifest=runpy.run_path(str(path))["check_base"](reviewed=mode=="reviewed")
    actual={}
    for name,record in manifest["replacements"].items():
        if "module" not in record:continue
        loaded=Path(sys.modules[record["module"]].__file__).resolve()
        target=(path.parent/record["reviewed_file"] if mode=="reviewed" else home/name).resolve()
        digest=sha256(loaded.read_bytes()).hexdigest()
        assert loaded==target and digest==record["reviewed_sha256" if mode=="reviewed" else "development_sha256"]
        actual[name]=dict(file=loaded.relative_to(home).as_posix(),sha256=digest)
    save(out/(mode+".json"),dict(mode=mode,candidate=ref(PKG),loaded=actual,observed_at=now()))


def workspace():
    out=RELEASE/"components";out.mkdir()
    save(out/"protocol.json",dict(candidate=ref(PKG),registered_at=now(),driver=ref(SELF),
        expected="In separate clean processes, both launcher modes load all exact designated module bytes."))
    start=now()
    with TemporaryDirectory(prefix="c018-") as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        statuses={}
        for mode in ("current","reviewed"):
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"modules",home,mode,out],cwd=ROOT,capture_output=True)
            (out/(mode+".log")).write_bytes(p.stdout+p.stderr);statuses[mode]=p.returncode
    save(out/"execution.json",dict(started_at=start,ended_at=now(),registration=ref(out/"protocol.json"),candidate=ref(PKG),exit_codes=statuses,
        records=[ref(p) for p in sorted(out.glob("*")) if p.is_file()]))
    assert not any(statuses.values()),statuses


def ac10():
    out=RELEASE/"ac10"/"run-001";out.mkdir(parents=True)
    original=read(OLD/"protocol.json")
    for pin in [*original["dataset"],original["adapted_harness"],original["oracle"],*original["test_code"].values()]:
        assert ref(ROOT/pin["path"])==pin
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(PKG),original=ref(OLD/"protocol.json"),
        registered_at=now(),driver=ref(SELF),tool=ref(Path(engineering.__file__)),cases=original["cases"],
        criteria=original["criteria"],dataset=original["dataset"],oracle=original["oracle"],
        expectation=engineering.EXPECTED,registration="Synthetic DuckDB/dbt and local RDL report receiver only. Test the original registered P/N/R, including absent source and upstream contract change. Require native v1/v2 evidence and exact P/N/R study predicates."))
    start=now();reg=ref(out/"protocol.json");save(out/"start.json",dict(started_at=start,registration=reg,candidate=ref(PKG)))
    with TemporaryDirectory(prefix="eng018-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        for path in engineering.TOOLS:
            target=home/path.relative_to(ROOT);target.parent.mkdir(exist_ok=True,parents=True)
            assert not target.exists()
            shutil.copyfile(ROOT/original["adapted_harness"]["path"] if path==engineering.CASES/"run_case.py" else path,target)
        def launch(label):
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",engineering.__file__,"child",home,out,label,sys.executable],cwd=ROOT,capture_output=True,timeout=900)
            (out/(label+".log")).write_bytes(p.stdout+p.stderr);return p.returncode
        with ThreadPoolExecutor(3) as pool:codes=dict(zip(engineering.EXPECTED,pool.map(launch,engineering.EXPECTED)))
    cases={}
    for label in codes:
        if codes[label]:continue
        identity="T-AC10-"+label
        path=out/identity/"actual.json";prev=OLD/identity/"actual.json"
        current=read(path);before=read(prev)
        assert [r["test"] for r in current["checks"]]==[r["test"] for r in before["checks"]]
        assert len(current["checks"])==engineering.EXPECTED[label] and all(r["actual"]==r["expected"] and r["passed"] for r in current["checks"])
        assert current["commit"]==before["commit"] and current["feature_branch"]==before["feature_branch"]
        assert set(current["tests"])=={"v1","v2"} and all(r["source_role"]=="sim-a-reader" for r in current["source_endpoints"].values())
        cases[identity]=dict(checks=len(current["checks"]),original=ref(prev),current=ref(path),commit=current["commit"],build=current["build"],
            native_invocations=[r["invocation"] for r in current["tests"].values()])
    save(out/"execution.json",dict(candidate=ref(PKG),registration=reg,started_at=start,ended_at=now(),exit_codes=codes,cases=cases,
        raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    assert not any(codes.values()) and len({a for v in cases.values() for a in v["native_invocations"]})==6


def setup_quantity():
    quantity.OUT=RELEASE
    quantity.PKG=PKG
    quantity.CHECK=RELEASE/"quantity"
    quantity.__file__=str(SELF)


if __name__=="__main__":
    action=sys.argv[1];setup_quantity()
    if action=="modules":modules(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    elif action=="workspace":workspace()
    elif action=="ac10":ac10()
    elif action=="quantity":quantity.run_quantity()
    elif action=="child":
        app,work=map(Path,sys.argv[2:])
        quantity.study.OUT=quantity.prior.OUT=quantity.CHECK
        quantity.prior.execute(app,work)
        extra=work/"additional";extra.mkdir()
        quantity.live_checks(app,extra)
    else:raise ValueError(action)

