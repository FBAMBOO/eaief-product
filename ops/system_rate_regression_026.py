"""Repeat the matched numeric panel, admitting derived facts only in its registered validation arms."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial
from system_choice_operations_025 import freeze
from system_rate_operations import TASKS

OUT=trial.BASE/"remediation-026/quality/fixed"
ZIP=trial.BASE/"release-026/candidate/EAIEF-REF.zip"


def worker(home,index):
    trial.OUT=OUT
    previous=trial.original
    def cases(i):
        return [c for c in previous(i) if c["task"] in TASKS]
    trial.original=cases
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import context_fixture
    fixture=context_fixture.authority

    @contextmanager
    def registered_authority(inputs,pg,out,cases):
        allowed={c["case"] for c in cases if all("validation:typed-packet" in args[4] for args in c["seeds"].values())}
        with fixture(inputs,pg,out,cases) as scope:
            def grant(task,rev,overrides):
                if task in allowed:
                    overrides=dict(overrides,rate_comparison=dict(heading="CASE-01 monthly",periods=["2026-10","2026-11"]))
                scope["grant"](task,rev,overrides)
            yield dict(scope,grant=grant)
    context_fixture.authority=registered_authority
    trial.worker(home,index)


def run(indices):
    OUT.mkdir(parents=True,exist_ok=True);reg=OUT/"protocol.json"
    source=trial.ROOT/"evidence/isolated-development/20261130/matrix-concise/sources.sqlite"
    with sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        assert db.execute("SELECT count(*) FROM sources WHERE domain='CASE-01' AND name='monthly' AND kind='data' AND live=1").fetchone()==(1,)
    freeze(reg,dict(registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        candidate=trial.pin(ZIP),comparator=trial.pin(trial.BASE/"remediation-025/quality/fixed/protocol.json"),
        native_driver=trial.pin(Path(trial.__file__).resolve()),driver=trial.pin(Path(__file__).resolve()),
        sources=trial.pin(source),source_query=trial.pin(trial.ROOT/".runtime/verified/F11/input_v1/pilot/query_sqlite.sql"),
        tasks=list(TASKS),denominator=126,method="Keep every original numeric key, actual 640-character source envelope, option and seed with original native token and output budget. Publish heading and period metadata only when the originally recorded operations included validation:typed-packet. No restoration or extra retrieval. Obtain derived values from the actual model prompt only; a correct native proposal still needs its original scoped product action.",
        criteria="Frozen 024 references, 025 same keys as current counterfactual, 026 one native ABC draw per key. Show eligibility, verified/unresolved rates, business joint and controls separately."))
    assert trial.pin(ZIP)["sha256"]=="b8db4eeb9e3507a11604f42bc5e61d55ce78b2249a46ac17db92f8bf93bb0f62"
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=ZIP
    with TemporaryDirectory(prefix="rate026-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.stage(home,"trial")
        def start(i):
            with (OUT/f"worker-{i}.log").open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),home,str(i)],cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(start,indices))


if __name__=="__main__":
    if len(sys.argv)==3:worker(Path(sys.argv[1]).resolve(),int(sys.argv[2]))
    else:run([int(sys.argv[1])] if len(sys.argv)==2 else range(3))
