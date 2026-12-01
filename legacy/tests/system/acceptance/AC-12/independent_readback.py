"""Offline independent QA of the AC-12 readback protocol and its precise authorization guard."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import sys


ROOT = Path(__file__).resolve().parents[4]
LIVE = ROOT/"integrations/20261126/W12-A12-readback"
RAW = ROOT/"evidence/W12-A12/formal-build003-001/scenario"
IDS = ["T-AC12-"+suffix for suffix in "PNR"]
P,N,R=IDS


def sha(raw):
    return sha256(raw).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def save(path, doc):
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False)+"\n","utf8")


def imported(source, name):
    dep={"__name__":"independent_readback_test","__file__":str(LIVE/name)}
    exec(compile((source/name).read_bytes(), str(LIVE/name), "exec"), dep)
    return dep


def removed_control(rows):
    rows[:] = [r for r in rows if r["test"]!="changed parameter cannot consume original approval"]


def rewritten_control(rows):
    target, = (r for r in rows if r["test"]=="changed parameter cannot consume original approval")
    target["expected"] = target["actual"] = False


def erased_receipt(cases):
    cases[P]["after"]["receipts"] = []


def edited_recovery(cases):
    recovery=cases[N]["unknown_reconciliation"]
    recovery["before_readback"]["receipts"][0][5] = 300
    recovery["after_readback"]["receipts"][0][5] = 300


def duplicate_case_control(rows):
    row=next(r for r in rows if r["case"]==R)
    rows.append(deepcopy(row))


def draft_cross_link(sources):
    table=sources[P]["business_contracts"]
    items=list(table.values())
    a,b=items[:2]
    for name in ("draft","draft_request","draft_approval","draft_public_keys","draft_signatures"):
        a[name]=deepcopy(b[name])


def test_guard(source, dir_path):
    # If registration has unexpectedly changed, the canary prevents starting a product fixture.
    out=dir_path/"must-never-open"
    problems=[]
    def audit(event,args):
        if event in {"subprocess.Popen","socket.connect","socket.bind"} or (event=="os.mkdir" and Path(args[0])==out):
            problems.append(event)
            raise RuntimeError("Unexpected attempt to start test under a different protocol")
    sys.addaudithook(audit)
    try:
        imported(source,"retest.py")["run"](ROOT/".runtime/verified",dir_path/"no-service",out)
    except (ValueError,KeyError,RuntimeError,AssertionError) as exc:
        return {"rejection":str(exc),"before_product":not problems and not out.exists(),
                "guard_refused":"requires its own registered" in str(exc) or "not ready" in str(exc).lower()}
    return {"rejection":None, "before_product":False, "guard_refused":False}


def examine(source, out):
    protocol=load(source/"retest-protocol.json")
    compare=imported(source,"contract_readback.py")["examine"]
    primary=compare(RAW)
    save(out/"original-comparison.json",primary)
    probes=[
        ("missing mandatory parameter check","checks.json",removed_control),
        ("rewritten both actual and expected","checks.json",rewritten_control),
        ("empty control set","checks.json",lambda x:x.clear()),
        ("duplicate uncontrolled row","checks.json",duplicate_case_control),
        ("removed native signature","isolation.json",lambda x:x[P]["business_contracts"]["approved-effect"]["native_approval"].pop("signature")),
        ("changed independent planning signature","isolation.json",lambda x:x[N]["business_contracts"]["approved-effect"]["draft_signatures"].update(approver="00"*64)),
        ("original effect receipt missing","cases.json",erased_receipt),
        ("P both expired and superseded original witnesses missing","cases.json",lambda x:x[P]["denied_sources"].clear()),
        ("N recovered effect data disagree with signed business quantity","cases.json",edited_recovery),
        ("N no observed exact replay","cases.json",lambda x:x[N]["negative"]["approval_replay"].update(repeat="missing")),
        ("N source epoch retained old version","cases.json",lambda x:x[N]["epoch"]["state"].__setitem__(2,1)),
        ("R accepted job no longer verified","cases.json",lambda x:next(j for j in x[R]["journal"]["jobs"] if j[1]=="approved-effect").__setitem__(3,"denied")),
        ("valid whole planning signature set belongs to different native action","isolation.json",draft_cross_link),
        ("P original current approval substituted for its actual expired one","cases.json",lambda x:
            x[P].update(expired_approval=load(RAW/"isolation.json")[P]["business_contracts"]["p-expired-approval"]["native_approval"])),
        ("R superseded source witness was a different target","cases.json",lambda x:
            x[R]["revised"].update(target="unrelated-source")),
        ("N recorded pre-change source epoch was already the advanced epoch","cases.json",lambda x:
            x[N]["epoch_before"]["state"].__setitem__(2,2)),
    ]
    mutations=[]
    for name,member,edit in probes:
        with TemporaryDirectory() as temp:
            case=Path(temp)/"case"
            shutil.copytree(RAW,case)
            value=load(case/member)
            edit(value)
            save(case/member,value)
            manifest=load(case/"manifest.json")
            manifest["raw"][member]=sha((case/member).read_bytes())
            save(case/"manifest.json",manifest)
            try:
                compare(case)
            except (ValueError,KeyError,IndexError,TypeError,StopIteration,AssertionError) as exc:
                rejected,reason=True,type(exc).__name__+": "+str(exc)
            except Exception as exc:
                if type(exc).__name__!="InvalidSignature":
                    raise
                rejected,reason=True,"InvalidSignature"
            else:
                rejected,reason=False,None
            mutations.append(dict(probe=name,rejected=rejected,reason=reason))
    gate=test_guard(source,out)
    checked={p:sha((ROOT/p).read_bytes())==h for p,h in (protocol["support"]|protocol["frozen_inputs"]).items()}
    checked.update(driver=sha((source/"retest.py").read_bytes())==protocol["driver_sha256"],
                   case=sha((ROOT/protocol["case_driver"]["path"]).read_bytes())==protocol["case_driver"]["sha256"])
    doc=dict(time=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha((source/"retest-protocol.json").read_bytes()),
             observed_manifest_sha256=sha((RAW/"manifest.json").read_bytes()),exact_files=checked,
             complete_normal_materials=primary,negative_file_cases=mutations,prior_to_registration=gate)
    save(out/"checks.json",doc)
    print(json.dumps({r["probe"]:r["rejected"] for r in mutations}),gate)


if __name__=="__main__":
    out=Path(sys.argv[1]).resolve()
    if (out/"checks.json").exists():
        raise SystemExit("Choose a new independent evidence directory")
    examine(out/"as-reviewed",out)

