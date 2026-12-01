"""Run the three original AC-10 scenarios on the sealed 016-r2 release with the 005 reference inputs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from urllib.parse import unquote,urlsplit

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
PKG=BASE/"release-016/r2/candidate/EAIEF-REF.zip"
TEMP=Path(gettempdir())
CASES=ROOT/"tests/system/cases/CASE-03"
AC=ROOT/"tests/system/acceptance/AC-10/run.py"
TOOLS=[AC,CASES/"run_case.py",CASES/"oracle.json",ROOT/"tests/system/permit_guard.py",ROOT/"ops/project_dispatch.py"]
SERVICE=TEMP/"e3q11a/service/python.exe"
EXPECTED={"P":27,"N":25,"R":26}
PREVIOUS=ROOT/"evidence/W12-A10/attempt-002"
ADAPTED=("grain_mismatch","Missing matched employee-day values")


def timestamp():return datetime.now(timezone.utc).isoformat()


def ref(path):return dict(path=path.relative_to(ROOT).as_posix(),sha256=sha256(path.read_bytes()).hexdigest())


def read(path):return json.loads(path.read_bytes())


def save(path,data):
    with path.open("x",encoding="utf8") as f:json.dump(data,f,ensure_ascii=False,indent=2)


def audited(home,out,label,validator):
    from collections import Counter
    counts=Counter()
    approved=[home.resolve(),TEMP.resolve(),out.resolve()]
    def observe(event,body):
        if event=="sqlite3.connect":
            raw=str(body[0])
            if raw==":memory:":
                counts["sqlite:memory"]+=1
                return
            if raw.startswith("file:"):
                url=urlsplit(raw)
                if url.netloc and url.netloc!="localhost":raise PermissionError("Nonlocal SQLite source")
                raw=unquote(url.path)
                if os.name=="nt" and raw.startswith("/") and raw[2:3]==":":raw=raw[1:]
            p=Path(raw).resolve()
            if not any(p.is_relative_to(r) for r in approved):raise PermissionError("Source outside registered isolated roots")
            counts["sqlite:"+p.name]+=1
        if event=="socket.connect":
            address=body[1]
            if not isinstance(address,tuple) or not ipaddress.ip_address(address[0]).is_loopback:
                raise PermissionError("Only the reference loopback authority is registered")
            counts["socket:"+address[0]]+=1
    sys.addaudithook(observe)
    tool=runpy.run_path(str(home/AC.relative_to(ROOT)))
    plan=read(out/"protocol.json")
    case=next(r for r in plan["cases"] if r["id"].endswith("-"+label))
    location=out/case["id"]
    try:
        measured=tool["run_case"](label,case,home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
             TEMP/"e3q11c/dbt/python.exe",validator,TEMP/"eaief_e2_reportviewer_packages",TEMP/"eaief-e3-rdl-schema-1125",location)
        assert measured==EXPECTED[label]
    finally:
        save(out/(label+"-source-access.json"),dict(ended_at=timestamp(),driver="Python audit hook on the scenario process",
            guard="Every Python SQLite source opened by the scenario must lie within its local temporary or evidence root. Parent socket connects are limited to numeric loopback; child native dbt is a local only DuckDB target. No site credentials or remote connector provisioned.",
            observations=dict(sorted(counts.items())),native_runtime_scope="The audit hook instruments this process. Per-source dbt manifests, CI status and product source endpoints provide separate readback of native worker activity."))


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    archive=out/"tools";archive.mkdir()
    for path in [Path(__file__),*TOOLS]:
        target=archive/path.name if path!=AC else archive/"original-ac10.py"
        shutil.copyfile(path,target)
    source=(CASES/"run_case.py").read_text("utf8")
    assert source.count(ADAPTED[0])==1
    (archive/"case03-diagnostic.py").write_text(source.replace(*ADAPTED),"utf8")
    dag=ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"
    detail=next(n["detail"] for n in read(dag)["nodes"] if n["id"]=="W12-A10")
    inputs=ROOT/".runtime/verified/E3/integration/evidence-report-q11"
    history=read(PREVIOUS/"manifest.json")
    for name,expected in history["raw"].items():assert ref(PREVIOUS/name)["sha256"]==expected
    app=read(BASE/"release-016/r2/result.json")["candidate"]
    assert app==ref(PKG)
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=timestamp(),candidate=app,dag=ref(dag),card=detail["id"],
        cases=detail["system_cases"],criteria=detail["acceptance_baseline"],expected_assertions=EXPECTED,
        oracle=ref(CASES/"oracle.json"),dataset=[ref(inputs/ver/"source.json") for ver in ("v1","v2")],
        dataset_manifest=ref(ROOT/"evidence/W08-T02/attempt-003/manifest.json"),original=ref(PREVIOUS/"manifest.json"),
        original_independent=ref(ROOT/"evidence/W12-A10/independent-baselines-002/review.json"),
        verified_rollback=ref(BASE/"engineering/run-002/result.json"),driver=ref(archive/Path(__file__).name),
        test_code={p.relative_to(ROOT).as_posix():ref(p) for p in TOOLS},adapted_harness=ref(archive/"case03-diagnostic.py"),
        adapter="Original AC-10 run_case entry on newly isolated P, N and R. Change only the predeclared bad-grain diagnostic token in its external test helper to the exact message emitted by this build. The injected missing source and oracle, negative expectations, approved branch, keyed scopes, independently keyed workbooks, release/refusal and all assertions stay identical.",
        registration="Only this synthetic local project, pinned source snapshots, temporary Git feature branches and databases. Two ephemeral machine role keys and actual release target for each case. No site target. The current 005 gate dispatches this exact runner directly, without replaying historical authorizations. Predicates and counts cannot be edited after registration.",
        supersedes_failed_attempts=[ref(p) for p in sorted(out.parent.glob("run-*/failure.json"))]))
    protocol=ref(out/"protocol.json")
    started=timestamp()
    save(out/"start.json",dict(started_at=started,registration=protocol,candidate=app))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    try:
        with TemporaryDirectory(prefix="ac10r2-",ignore_cleanup_errors=True) as d:
            home=Path(d).resolve()
            candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
            for path in TOOLS:
                dest=home/path.relative_to(ROOT)
                dest.parent.mkdir(parents=True,exist_ok=True)
                assert not dest.exists()
                shutil.copyfile(archive/"case03-diagnostic.py" if path==CASES/"run_case.py" else path,dest)
            def fire(label):
                p=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"child",home,out,label,sys.executable],
                                 cwd=ROOT,capture_output=True,timeout=1200)
                (out/(label+".log")).write_bytes(p.stdout+p.stderr)
                return p.returncode
            with ThreadPoolExecutor(3) as pool:codes=dict(zip(EXPECTED,pool.map(fire,EXPECTED),strict=True))
            if any(codes.values()):raise ValueError(codes)
        rows={}
        for l,count in EXPECTED.items():
            c="T-AC10-"+l
            row=read(out/c/"actual.json")
            old=read(PREVIOUS/c/"actual.json")
            tests=[r["test"] for r in row["checks"]]
            assert len(tests)==count and tests==[r["test"] for r in old["checks"]]
            assert all(r["actual"]==r["expected"] and r["passed"] for r in row["checks"])
            assert old["commit"]==row["commit"] and old["feature_branch"]==row["feature_branch"]
            assert set(row["tests"])=={"v1","v2"} and all(r["source_role"]=="sim-a-reader" for r in row["source_endpoints"].values())
            rows[c]=dict(checks=count,old=ref(PREVIOUS/c/"actual.json"),current=ref(out/c/"actual.json"),
                         commit=row["commit"],build=row["build"],native_invocations=[v["invocation"] for v in row["tests"].values()])
        assert len({i for r in rows.values() for i in r["native_invocations"]})==6
        save(out/"execution.json",dict(registration=protocol,candidate=app,started_at=started,ended_at=timestamp(),cases=rows,
            raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file() and archive not in p.parents],
            total_assertions=78,result="3/3 original case observations, isolated synthetic reference target. Pending independent program adoption."))
    except Exception as err:
        save(out/"failure.json",dict(ended_at=timestamp(),registration=protocol,error=str(err)))
        raise


if __name__=="__main__":
    if sys.argv[1]=="child":
        audited(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4],Path(sys.argv[5]))
    else: run(BASE/"engineering"/"ac10"/sys.argv[1])
