"""Exercise the frozen native relation observations and isolate launcher loading modes on release 020."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,save,read,now,ref
from system_trace_release import paths,SERVICE

RELEASE,PKG=paths("020")
SELF=Path(__file__).resolve()
ACC=BASE/"acceptance"
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

def observations(out):
    native=read(out/"roots/native.json")
    old=read(ACC/"evidence-roots/run-001/native.json")
    witness=lambda r:{v["source"]:v["sha256"] for v in r["before"]["witnesses"]}
    expected={native[k]["source"]:native[k]["sha256"] for k in ("original","copy","retelling")}
    rows=native["source_records"];before=native["before"];after=native["withdrawn"]
    catalog=read(out/"catalog/checks.json")
    relations=[json.loads(line) for line in (out/"relations/checks.jsonl").read_text("utf8").splitlines()]
    aggregate=read(out/"aggregation/observations.json")
    checks={
        "three_authenticated_witnesses":len(before["witnesses"])==3 and witness(native)==expected=={r[0]:r[1] for r in rows} and all(r[3:5]==[True,True] for r in rows),
        "single_root":before["roots"]==[native["original"]["sha256"]] and before["value"]==11 and before["status"]=="candidate" and not before["published"],
        "withdrawal":after["status"]=="no_evidence" and after["roots"]==[] and after["witnesses"]==[] and not after["published"] and after["value"] is None,
        "certificate":native["certificates"]["baseline"]["certificate"]["outcome"]=="supported" and native["certificates"]["counter"]["reason"]=="counterevidence_or_gap" and bool(native["reopened_after_withdrawal"]),
        "original_discrepancy_preserved":len(witness(old))==2 and len(old["source_records"])==3,
        "twelve_catalog_checks":len(catalog)==12 and all(x["expected"]==x["actual"] and x["passed"] for x in catalog),
        "forty_seven_relations_checks":len(relations)==47 and all(x["expected"]==x["actual"] and x["passed"] for x in relations),
        "seven_aggregation_checks":len(aggregate)==7 and all(x["passed"] and x["actual"]["status"]==x["expected_status"] and x["actual"]["aggregation_comparison"]==x["expected_aggregation"] for x in aggregate),
        "four_graph_boundaries":"Ran 4 tests" in (out/"unit.log").read_text("utf8") and "OK" in (out/"unit.log").read_text("utf8"),
        "two_launcher_modes":all(read(out/(s+".json"))["candidate"]==ref(PKG) for s in ("current","reviewed"))}
    return checks

def run(attempt):
    out=RELEASE/"relations"/attempt;out.mkdir(parents=True)
    orig={k:ACC/k/"run-001/registration.json" for k in ("evidence-roots","catalog","relations")}
    reg=read(orig["evidence-roots"]);pc=read(orig["catalog"]);pr=read(orig["relations"])
    inputs=[reg["fixture"],reg["dataset"],*pc["assets"].values(),*pr["assets"]]
    for p in inputs:assert ref(ROOT/p["path"])==p
    for path in ("tests/catalog/derivation_roots.py","tests/catalog/aggregation_semantics.py","ops/system_release_018_compat.py"):
        inputs.append(ref(ROOT/path))
    save(out/"protocol.json",dict(revision="CR-F2-005",scope="FND-11 repair and affected source relation observations on isolated synthetic reference",candidate=ref(PKG),
        prior={k:ref(p) for k,p in orig.items()},prior_discrepancy=ref(BASE/"review/evidence-roots-018.json"),
        criteria=["Three distinct persisted source rows and three matching witnesses under exactly one root, value 11; root withdrawal must clear evidence. Supported then withdrawn original certificate, counterevidence prevents issuing.",
                  "Original 12 catalog + 47 relation + 7 aggregation checks match native actual records. Four graph edge tests and two cold launcher modes succeed."],
        registered_at=now(),fixture=inputs,driver=ref(SELF)))
    (out/"roots").mkdir()
    opening=now();save(out/"start.json",dict(started_at=opening,registration=ref(out/"protocol.json"),candidate=ref(PKG)))
    with TemporaryDirectory(prefix="e3020r-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        for pin in inputs:
            name=pin["path"]
            if name.startswith("tests/"):
                dest=home/name;dest.parent.mkdir(parents=True,exist_ok=True)
                if not dest.exists():shutil.copyfile(ROOT/name,dest)
                assert dest.read_bytes()==(ROOT/name).read_bytes()
        longtmp=str(Path(gettempdir()).resolve());pg=Path(longtmp)/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        env={**os.environ,"TMP":longtmp,"TEMP":longtmp,"PATH":str(pg)+os.pathsep+os.environ["PATH"]}
        jobs={"roots":[ROOT/reg["fixture"]["path"],home,out/"roots",ROOT/reg["dataset"]["path"]],
            "catalog":[home/pc["entry"],out/"catalog"],"relations":[home/pr["entry"],home/".runtime/verified",pg,out/"relations"],
            "unit":[home/"tests/catalog/derivation_roots.py","-v"],"aggregation":[home/"tests/catalog/aggregation_semantics.py",out/"aggregation"]}
        for s in ("current","reviewed"):jobs[s]=[SELF,"mode",home,s,out]
        def invoke(item):
            name,command=item;proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",*command],env=env,cwd=ROOT,capture_output=True,timeout=480)
            (out/(name+".log")).write_bytes(proc.stdout+proc.stderr)
            return name,proc.returncode
        with ThreadPoolExecutor(max_workers=3) as pool:codes=dict(pool.map(invoke,jobs.items()))
    checks=observations(out) if not any(codes.values()) else {}
    save(out/"execution.json",dict(registered=ref(out/"protocol.json"),candidate=ref(PKG),started_at=opening,ended_at=now(),exit_codes=codes,checks=checks,
        passed=bool(checks) and all(checks.values()) and not any(codes.values()),raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    assert read(out/"execution.json")["passed"],(codes,checks)

if __name__=="__main__":
    if sys.argv[1]=="mode":
        import system_release_018_compat as helper
        helper.PKG=PKG;helper.modules(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:run(sys.argv[1])

