"""Test the 024 context-consuming source certificate and its reversible derivation graph."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_release_020_branches as branches
from reference_dispatch import ref, read, content
from system_dispatch import frozen_file, encoded, RUN, ROOT, stamp
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env


def run():
    folder=RUN/"release-024/roots-and-branches/run-001"
    folder.mkdir(parents=True,exist_ok=True)
    if (folder/"end.json").exists():
        assert all(r["exit"]==0 for r in read(ref(folder/"end.json"))["executions"])
        return
    candidate=RUN/"release-024/candidate/EAIEF-REF.zip"
    original=ref(RUN/"acceptance/evidence-roots/run-001/registration.json")
    previous=ref(RUN/"release-020/derivation-branches/run-001/protocol.json")
    sample=read(original)
    for pin in (sample["fixture"],sample["dataset"],read(previous)["fixture"]):
        content(pin)
    ledger=read(ref(RUN/"dispatch/current.json"))["ledger"]
    assert not read(ledger)["nodes"]["W12-F11"]["waiting_on"]
    reg=frozen_file(folder/"protocol.json",encoded(dict(revision="CR-F2-005",candidate=ref(candidate),registered_at=stamp(),
        ledger=ledger,runner=ref(Path(__file__).resolve()),roots=original,branches=previous,source=sample["dataset"],
        branch_runner=ref(Path(branches.__file__).resolve()),prior_review=ref(RUN/"review/evidence-roots-020.json"))))
    start=stamp()
    def execute(name):
        out=folder/name
        out.mkdir()
        with TemporaryDirectory(prefix="eaief-root-024-") as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=candidate;candidate_env.stage(home,"trial")
            args=[ROOT/sample["fixture"]["path"],home,out,ROOT/sample["dataset"]["path"]] if name=="roots" else [branches.SELF,"worker",home,out]
            proc=subprocess.run([branches.SERVICE,"-I","-B","-X","utf8",*args],cwd=ROOT,capture_output=True,timeout=360)
            (out/"run.log").write_bytes(proc.stdout+proc.stderr)
            return dict(group=name,exit=proc.returncode,raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()])
    with ThreadPoolExecutor(2) as pool:
        runs=list(pool.map(execute,("roots","branches")))
    frozen_file(folder/"end.json",encoded(dict(registration=reg,candidate=ref(candidate),started_at=start,ended_at=stamp(),executions=runs)))
    assert all(r["exit"]==0 for r in runs),runs


if __name__=="__main__":
    run()
