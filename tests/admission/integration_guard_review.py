"""Review placement, cold imports, and real historic/live permit bindings without running a CASE."""
import base64
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"ops"),str(ROOT/"tests/system")]
from f4_permits import instant,validate
from f4_preparation import build_f4_catalog
from permit_guard import start
from incremental_decisions import fingerprint

def read(path):return json.loads(path.read_bytes())

def run(out):
    checked=[]
    def check(label,got,expect):
        checked.append(dict(test=label,actual=got,expected=expect))
        if got!=expect:raise AssertionError(checked[-1])
    def denial(fn):
        try:fn()
        except (ValueError,RuntimeError) as e:return str(e)
        return ""
    folder=ROOT/"evidence/admission/project-development/dispatch"
    history=next(p for p in (folder/"permit-inputs").glob("*.json") if
       read(p)["hashes"][0]=="896be53e20b16f4d4a5716de959186e88e3c87b94b03968a10aa0edd2fcbdfb5")
    record=read(history)
    orig,source,_=[base64.b64decode(v) for v in record["originals"]]
    original=json.loads(orig)
    moment=instant(json.loads(source)["received_at"])
    old=build_f4_catalog(ROOT,original["dag_sha256"],registry_ref=record["registry"],at=moment)
    now=build_f4_catalog(ROOT,original["dag_sha256"])
    historical=validate(orig,old,now=moment)
    check("38 historic decisions validate at original receive time",len(historical["decisions"]),38)
    check("legacy decisions are rejected when submitted as new decisions against revised objects",bool(denial(lambda:validate(orig,now))),True)
    fixes={"W12-T08":ROOT/"integrations/20261126/W12-T08/build.json","W12-T09":ROOT/"integrations/20261126/W12-T09/build-003/manifest.json"}
    for k,b in fixes.items():
        row=next(r for r in now["items"] if r["node_id"]=="S-SCOPE-"+k)
        former=next(r for r in historical["decisions"] if r["node_id"]==row["node_id"])
        offer=row["permit_offer"]
        check(k+" intact old permit",row["registered_permit"]["target_sha256"],former["target_sha256"])
        check(k+" historic material has no revised build",former["target"].get("integration_build"),None)
        check(k+" new object awaits own decide/sha",offer["eligible"] and offer["target_sha256"]!=former["target_sha256"],True)
        check(k+" target digest",offer["target_sha256"],fingerprint(offer["target"]))
        new=offer["target"]["integration_build"]["manifest"]
        check(k+" candidate points at exact immutable file",[new["path"],new["sha256"]],[b.relative_to(ROOT).as_posix(),sha256(b.read_bytes()).hexdigest()])
        ticket=offer["target"]["integration_build"]["retest_protocol"]
        protocol=ticket["protocol"]
        doc=read(ROOT/protocol["path"])
        check(k+" protocol bytes are included in offered object",protocol["sha256"],sha256((ROOT/protocol["path"]).read_bytes()).hexdigest())
        check(k+" protocol has the same product subject and card",[doc["node_id"],doc["manifest_sha256"]],[k,new["sha256"]])
        check(k+" offered entry bytes",doc["driver_sha256"],sha256((ROOT/doc["driver_path"]).read_bytes()).hexdigest())
        review=read(ROOT/ticket["review"]["path"])
        check(k+" independent review covers exact protocol",[review["subject_sha256"],review["reviewer_id"]!=review["producer_id"]],[protocol["sha256"],True])
        check(k+" current old official authorization cannot open revised driver",bool(denial(lambda:start(k,build=b))),True)
    with TemporaryDirectory() as empty:
        orig_cwd=Path.cwd()
        os.chdir(empty)
        try:
            r08=runpy.run_path(str(fixes["W12-T08"].parent/"retest.py"),run_name="review_import_only_08")
            check("T08 imports governance guard before invoking code",r08["start"] is start,True)
            d=runpy.run_path(str(fixes["W12-T09"].parents[1]/"runtime.py"),run_name="review_import_only_09")
            with d["load_product"](fixes["W12-T09"]) as extracted:
                entry=extracted/"tests/system/cases/CASE-05/run_case.py"
                check("T09 guarded CASE driver bytes",sha256(entry.read_bytes()).hexdigest(),read(fixes["W12-T09"])["artifact"]["members"]["tests/system/cases/CASE-05/run_case.py"])
                cold=runpy.run_path(str(entry),run_name="review_import_only_case")
                check("T09 cold module shares the original governance guard",cold["start"] is start,True)
                check("T09 source adapter resolves from extracted archive",Path(sys.modules["eaief.execution"].__file__).is_relative_to(extracted),True)
                check("T09 stage uses command-line external signed input directory",cold["run"].__code__.co_varnames[:4]==("inputs","pg","out","build"),True)
            check("no formal case output in initially empty working directory",list(Path(empty).iterdir()),[])
        finally:os.chdir(orig_cwd)
    doc=dict(reviewed_at=datetime.now(timezone.utc).isoformat(),reviewer="Codex /root/platform",checks=checked,
        status="PASS",formal_runs=0,current_limits="CAP-04 still needs task-bound M04 stage receipts, M05 V1/V2 and observable model projection. CASE-05 has no new formally observed outcome yet.")
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n","utf8")
    print(len(checked),sha256(out.read_bytes()).hexdigest())

if __name__=="__main__":run(Path(sys.argv[1]).resolve())
