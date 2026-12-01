"""Verify the combined distribution and independently enrolled original qualification."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import CHOICES, LOCK, WS, inventory
from verify_system_observed import finish
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-033"
RELEASE=OUT.parent/"release-033"
ADAPTER="adapters/engineering/__init__.py"


def installation():
    impact=read(RELEASE/"impact.json")
    package,parent,component=(checked(impact[k]) for k in ("candidate","parent","component"))
    assert package==RELEASE/"candidate/EAIEF-REF.zip" and parent==OUT.parent/"release-032/candidate/EAIEF-REF.zip"
    receipt=read(checked(impact["build"]))
    assert receipt["candidate_sha256"]==ref(package)["sha256"] and receipt["previous"]==ref(parent)["sha256"]
    with ZipFile(package) as z,ZipFile(parent) as old,ZipFile(component) as sibling:
        current,prior=inventory(z),inventory(old)
        assert current.keys()==prior.keys() and z.read(ADAPTER)==sibling.read(ADAPTER)
        changes={p for p in current if current[p]!=prior[p]}
        assert changes=={CHOICES,ADAPTER,LOCK,WS} and impact["product_sha256"]==current[CHOICES]
        assert {r["path"]:(r["before"],r["after"]) for r in receipt["changed"]}=={p:(prior[p],current[p]) for p in changes}
        assert receipt["byte_identical"]=={p:h for p,h in current.items() if p not in changes}
        pins=json.loads(old.read(LOCK))
        assert pins["added"][CHOICES]==prior[CHOICES] and pins["replacements"][ADAPTER]["development_sha256"]==prior[ADAPTER]
        pins["added"][CHOICES]=current[CHOICES]
        pins["replacements"][ADAPTER]["development_sha256"]=current[ADAPTER]
        assert pins==json.loads(z.read(LOCK)) and old.read(WS).count(prior[LOCK].encode())==1
        assert old.read(WS).replace(prior[LOCK].encode(),current[LOCK].encode())==z.read(WS)
        index=sha256(z.read("inventory.json")).hexdigest()
    windows={}
    for mode,view in (("registered","U01"),("isolated","U04")):
        f=RELEASE/"installation/033"/mode
        end=read(f/"complete.json")
        assert (end["release"],end["mode"],end["clean_install_removed"])==("033",mode,True)
        names=("installation.json","browser.json","browser-attach.json","before-close.json","after-close.json")
        assert set(end["results"])==set(names) and all(checked(end["results"][n])==f/n for n in names)
        start,browser,attached,before,after=(read(f/n) for n in names)
        assert start["candidate_sha256"]==impact["candidate"]["sha256"] and start["inventory_sha256"]==index
        assert start["validated_members"]==len(current) and start["launcher_sha256"]==current["ops/open_workspace.py"]
        assert start["at"]<browser["at"]<attached["at"]<end["at"]
        for obs in (browser,attached):
            assert (obs["view"],obs["host"],obs["port"])==(view,"127.0.0.1",before["loopback_port"])
            assert dict(obs["responses"])=={k:200 for k in ("/workspace/"+view,"/api/session","/api/views","/api/views/"+view)}
        exits=read(f/"native-exits.json")
        parents={s["pid"]:s["ppid"] for s in before["processes"]}
        assert set(exits)=={"powershell","supervisor","worker"} and all(s["exit"]==0 for s in exits.values())
        assert before["parent"]==parents[exits["supervisor"]["pid"]]==exits["powershell"]["pid"]
        assert parents[exits["worker"]["pid"]]==exits["supervisor"]["pid"]
        assert set(after["native_pids"])=={s["pid"] for s in before["clusters"]} and after["native_postmasters"]>0
        assert after["tracebacks"]==after["exit"]==after["stderr_bytes"]==0 and not after["remaining_browser_descendants"]
        assert all(after[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
        windows[mode]=dict(start=start["at"],end=end["at"],receipt=ref(f/"complete.json"),exits=ref(f/"native-exits.json"))
    assert windows["registered"]["end"]<windows["isolated"]["start"]
    return immutable(AREA/"review/installation.json",dict(program=ref(Path(__file__).resolve()),
        impact=ref(RELEASE/"impact.json"),candidate=impact["candidate"],parent=impact["parent"],component=impact["component"],
        members=len(current),changes=sorted(changes),modes=windows))


def qualification():
    from verify_system_retrieval_gate_033 import verify as regrade
    proof=regrade()
    result=read(checked(proof))
    reg,sealed=result["registration"],result["sealed"]
    plan,end=read(checked(reg)),read(checked(sealed))
    assert end["candidate"]==plan["candidate"]==result["candidate"]==ref(RELEASE/"candidate/EAIEF-REF.zip")
    assert result["margin"]==-.05 and end["registration"]==reg
    raw=[proof,result["program"],plan["source_builder"]]
    clocks=[]
    for mode in ("fixed","free"):
        panel,segment=result["regimes"][mode],end["regimes"][mode]
        assert panel["per_arm"]==72 and len(panel["keys"])==144 and panel["noninferior"]==(panel["paired_ci95"][0]>=-.05)
        raw.extend(segment["sources"]+segment["rows"])
        for pin in segment["rows"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                start,stop=db.execute("SELECT min(started),max(finished) FROM cells").fetchone()
            clocks.append((start,stop,pin))
    passed=all(result["regimes"][m]["noninferior"] for m in ("fixed","free"))
    assert passed==result["all_noninferior"]
    start,stop=min(r[0] for r in clocks),max(r[1] for r in clocks)
    assert plan["registered_at"]<=start<=stop<=end["finished"]
    message=("Both original budget regimes met the registered noninferiority criterion." if passed
             else "The combined candidate missed the original noninferiority criterion in at least one budget regime.")
    return finish("model-qualification-033",Path(__file__).resolve(),reg,sealed,
        [("TRIAL-I-EVALUATION","PARTIAL" if passed else "FAIL",message,proof)],plan["public_metadata"],raw,start,stop,
        [reg,sealed,*[pin for first,last,pin in clocks if first==start or last==stop]],
        "A separately staged integrated candidate, same synthetic corpus, constrained local model and original 24-task, three-seed paired qualification.")


def outcome():
    original=ref(AREA/"review/overall-gate.json")
    blinded=ref(AREA/"review/blind-fresh.json")
    regression=ref(AREA/"review/blind-regression.json")
    boundary=ref(AREA/"budget/review.json")
    grade,blind,prior,limits=[read(checked(r)) for r in (original,blinded,regression,boundary)]
    candidate=ref(RELEASE/"candidate/EAIEF-REF.zip")
    assert candidate==grade["candidate"]==blind["candidates"]["033"]==prior["candidates"]["033"]==limits["candidate"]
    basis=ref(AREA.parent/"remediation-031/diagnosis/independent.json")
    old=read(checked(basis));rows={}
    for mode in ("fixed","free"):
        panel=grade["regimes"][mode]
        cells={(r["task"],r["seed"],r["arm"]):r for r in panel["keys"]}
        harms=[r for r in old["paired"] if r["mode"]==mode and r["result"]=="harm"]
        assert len(harms)==3 and len(cells)==144 and grade["margin"]==-.05
        repaired=[]
        for r in harms:
            full=cells[r["task"],r["seed"],"D_full"]
            assert full["previous_raw"]==r["raw"][1] and full["expected"]==r["gold"]
            if full["correct"]:
                repaired.append([r["task"],r["seed"]])
        assert panel["noninferior"]==(panel["paired_ci95"][0]>=-.05)
        rows[mode]=dict(scores=panel["arm_scores"],per_arm=72,ci95=panel["paired_ci95"],noninferior=panel["noninferior"],
            original_harms_repaired=repaired,new_blind=blind["results"][mode],blind_contrast=blind["comparisons"][mode]["contrasts"]["033_retrieval"],
            decisive_reversals=blind["comparisons"][mode]["contrasts"]["033_decisive_reversal"])
    passed=all(r["noninferior"] for r in rows.values())
    assert grade["all_noninferior"]==passed
    return immutable(AREA/"review/outcome.json",dict(program=ref(Path(__file__).resolve()),candidate=candidate,
        diagnosis=basis,original=original,new_blind=blinded,blind_regression=regression,budget=boundary,regimes=rows,
        budget_compatibility_preserved=limits["prior_admissions_preserved"],original_noninferiority=passed,
        model_gate_disposition="ORIGINAL_CRITERION_MET" if passed else "HOLD_NONINFERIORITY",
        scope="Two original budgets determine the paired model gate. The separately reported blind results and operational subscopes retain their own denominators."))


if __name__=="__main__":
    print({"installation":installation,"qualification":qualification,"outcome":outcome}[sys.argv[1]]())
