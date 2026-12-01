"""Freeze and run the 016-r2 Context Inspector task against isolated synthetic evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
PKG=BASE/"release-016/r2/candidate/EAIEF-REF.zip"
SERVICE=Path(gettempdir())/"e3q11a/service/python.exe"
TESTS=("context_inspector","context_inspector_browser","context_inspector_deltas","review_context_inspector")
DATA=ROOT/"integrations/20261126/W12-T08-context-v2/overlay.zip"


def now():return datetime.now(timezone.utc).isoformat()


def ref(path):return dict(path=path.relative_to(ROOT).as_posix(),sha256=sha256(path.read_bytes()).hexdigest())


def read(path):return json.loads(path.read_bytes())


def save(path,doc):
    with path.open("x",encoding="utf8") as f: json.dump(doc,f,ensure_ascii=False,indent=2)


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    card=next(t for t in read(ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json")["tasks"] if t["id"]=="W11-U04")
    archive=out/"registered"
    archive.mkdir()
    scripts=[Path(__file__),ROOT/"ops/system_inspector_channels.py",*(ROOT/f"tests/ui/{name}.py" for name in TESTS)]
    for path in scripts:shutil.copyfile(path,archive/path.name)
    assert read(BASE/"release-016/r2/result.json")["candidate"]==ref(PKG)
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),candidate=ref(PKG),task=card["id"],
        task_card=card,dag=ref(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"),data_origin="SYNTHETIC",dataset=ref(DATA),
        registered_tools=[ref(archive/path.name) for path in scripts],supersedes_failed_attempts=[ref(p) for p in sorted(out.parent.glob("run-*/failure.json"))],
        expected=dict(roles={"context-requester":31,"context-auditor":1,"task-analyst":0},operations=["inspect","version_diff"],
            denied_write="set_status",stale=409,withdrawn_export=403,states=["loading","empty","denied","stale","error","partial"],
            presentation="Actual CLI + localhost HTTP + visible Chrome, shared authenticated dataset, native signed packet projections. Main workflow via keyboard, two locales and registered timezone settings.",
            versions=[1,2],atoms=4,delta={"added":0,"removed":1,"replaced":1},metrics=["unobservable","estimate","actual"],
            result="All expected states and domain boundary controls on exact candidate required. No enterprise or F5 claim."),
        isolation="Separate temporary PostgreSQL authorities, SQLite and private loopback per test. Runtime tickets discarded after local use."))
    protocol=ref(out/"protocol.json")
    opening=now();save(out/"start.json",dict(started_at=opening,registration=protocol,candidate=ref(PKG)))
    try:
        with TemporaryDirectory(prefix="u04r2-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve()
            candidate_env.CANDIDATE=PKG
            candidate_env.stage(home,"trial")
            with ZipFile(PKG) as z:
                assert z.read(DATA.relative_to(ROOT).as_posix())==DATA.read_bytes()
            for name in TESTS:
                path=home/f"tests/ui/{name}.py"
                path.parent.mkdir(parents=True,exist_ok=True)
                assert not path.exists()
                shutil.copyfile(archive/path.name,path)
            paths=home/"tests/ui";system=Path(sys.executable)
            product=home/"_u04_product"
            def invoke(label,argv):
                p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*argv],cwd=ROOT,capture_output=True,timeout=600)
                (out/(label+".log")).write_bytes(p.stdout+p.stderr)
                if p.returncode:raise ValueError(label+" exited "+str(p.returncode))
            def initial():
                try:
                    invoke("primary",[paths/"context_inspector.py",product,system])
                finally:
                    if product.exists():shutil.copytree(product,out/"primary")
                invoke("fresh-reader",[paths/"review_context_inspector.py",out/"fresh-reader",product/"manifest.json"])
            channels=out/"channels";channels.mkdir()
            def multi_channels():
                invoke("channels",[ROOT/"ops/system_inspector_channels.py",home,channels,system])
            def deltas():invoke("deltas",[paths/"context_inspector_deltas.py",out/"deltas"])
            with ThreadPoolExecutor(3) as pool:
                jobs=[pool.submit(fn) for fn in (initial,multi_channels,deltas)]
                failures=[]
                for job in jobs:
                    try:job.result()
                    except Exception as err:failures.append(str(err))
                if failures:raise ValueError(failures)
        m=read(out/"primary/manifest.json")
        assert m["all_passed"]
        delta=read(out/"deltas/observations.json")
        assert delta["native_deltas"]==dict(previous=1,current=2,added=0,removed=1,replaced=1)
        checks=read(out/"fresh-reader/review.json")["checks"]
        assert all(checks.values())
        par=read(channels/"api-cli-parity.json")
        summary={role:(sum(map(len,r["pages"])) if "pages" in r else 0) for role,r in par.items()}
        save(out/"execution.json",dict(registration=protocol,candidate=ref(PKG),started_at=opening,ended_at=now(),
            dataset=ref(DATA),node=card["id"],primary_checks=m["checks"],secondary_checks=len(checks),role_rows=summary,
            browser_states=read(out/"primary/browser.json")["states"],native_deltas=delta["native_deltas"],
            raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file() and archive not in p.parents],
            isolated="Local Chromium, isolated native PostgreSQL, separate recipient, own SIM workspace."))
    except Exception as err:
        save(out/"failure.json",dict(ended_at=now(),registration=protocol,reason=str(err)))
        raise


if __name__=="__main__":run(BASE/"inspector"/sys.argv[1])
