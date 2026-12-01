"""Re-run the unmodified original failures, adjacent held cases and prior compatibility suites on release 018."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_definition_gate as originals
import system_evaluation_gate_a05_retry as windows
cards=originals.cards
BASE=cards.OUT
CANDIDATE=cards.ROOT/"evidence/system-revision/005/release-018/candidate/EAIEF-REF.zip"
FILES={"src/eaief/gates/profiles/__init__.py":"cd7c352515afd2ed240eab5fb41651638035bc91d8910326462fc2fd0eb1e410",
       "src/eaief/relations/__init__.py":"288ef2e5ba72ae32b5a6866fa7ca9c159931a818bae7cf1903d029f00b82a118"}
HARNESSES={"W12-A03":["tests/catalog/aggregation_semantics.py","tests/catalog/relations.py"],
           "W12-A05":["tests/gates/empty_task_spec.py","tests/gates/profiles.py"]}
def folder(task):return BASE/(task+"-remediation-018")
def run(task):
    out=folder(task);out.mkdir(exist_ok=True)
    before=originals.folder(task)
    if task=="W12-A05":before=before/"windows-observer"
    correct=HARNESSES[task];p=out/"protocol.json"
    with ZipFile(CANDIDATE) as z:
        for k,v in FILES.items():assert sha256(z.read(k)).hexdigest()==v
    plan=dict(revision="CR-F2-005",registered_at=json.loads(p.read_bytes())["registered_at"] if p.exists() else cards.now(),
      candidate=cards.ref(CANDIDATE),changed=FILES,prior_failed=cards.ref(before/"result.json"),dataset=cards.ref(cards.CARDS),
      original_executor=cards.ref(Path(originals.__file__).resolve()),windows_audit=cards.ref(Path(windows.__file__).resolve()),
      harnesses=[cards.ref(cards.ROOT/k) for k in correct],runner=cards.ref(Path(__file__).resolve()),source="SYNTHETIC",
      criterion="All original previously failed predicates must now pass unchanged on the packaged candidate. Include same-definition/corroborated, missing/legacy and prior stable 47 relation checks or full 2089 gate checks; preserve errors.")
    if p.exists():assert json.loads(p.read_bytes())==plan
    else:cards.atomic(p,cards.encoded(plan))
    if (out/"result.json").exists():return
    with TemporaryDirectory(prefix="e3fix-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=CANDIDATE;cards.candidate_env.stage(home,"trial")
        extras=correct[:]
        if task=="W12-A05":
            extras+=["evidence/X-SCOPE-W05-T02/independent-protocol/profiles.json","evidence/X-SCOPE-W05-T02/independent-protocol/commitment.json"]
        for rel in extras:
            path=home/rel
            if not path.exists():path.parent.mkdir(parents=True,exist_ok=True);os.link(cards.ROOT/rel,path)
            assert sha256(path.read_bytes()).digest()==sha256((cards.ROOT/rel).read_bytes()).digest()
        commands=[[__file__,home,task],[home/correct[0],out/"regression"]]
        pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        commands.append([home/correct[1],home/".runtime/verified",*([pg] if task=="W12-A03" else []),out/"legacy"])
        operations=[]
        for label,cmd in zip(("original","new-regressions","compatibility"),commands):
            start=cards.now()
            child=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",*cmd],cwd=home,capture_output=True)
            row=dict(label=label,start=start,end=cards.now(),code=child.returncode,stdout=child.stdout.decode("utf8","replace"),stderr=child.stderr.decode("utf8","replace"))
            cards.atomic(out/(label+".json"),cards.encoded(row));operations.append(row)
            if child.returncode:raise RuntimeError(row["stderr"][-800:])
    raw=json.loads((out/"raw.json").read_bytes());d=raw if task=="W12-A03" else raw["experiments"]
    current=all(all(r["criteria"].values()) for r in d)
    output=out/"regression/observations.json";legacy=out/"legacy/checks.jsonl"
    checks=[json.loads(x) for x in legacy.read_bytes().splitlines()]
    cards.atomic(out/"result.json",cards.encoded(dict(protocol=cards.ref(p),original=cards.ref(out/"raw.json"),
        regressions=cards.ref(output),legacy=cards.ref(legacy),original_scopes=len(d),new_scopes=len(json.loads(output.read_bytes())),
        legacy_count=len(checks),passed=current and all(o["code"]==0 for o in operations),operations=operations)))
if __name__=="__main__":
    if len(sys.argv)==3:
        home=Path(sys.argv[1]);task=sys.argv[2]
        if task=="W12-A03":originals.folder=lambda _:folder(task);originals.execute(home,task)
        else:windows.OUT=folder(task);windows.execute(home)
    else:run(sys.argv[1])
