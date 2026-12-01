"""Record the pre-registered noninferiority decision against the exact tested candidate."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save
from verify_system_overall_gate_030 import verify as regrade


def verify():
    proof=regrade()
    result=read(checked(proof))
    reg, end=result["registration"],result["sealed"]
    plan, execution=read(checked(reg)),read(checked(end))
    assert plan["candidate"]==result["candidate"]==ref(OUT.parent/"release-030/candidate/EAIEF-REF.zip")
    assert execution["registration"]==reg
    native, clocks=[],[]
    for mode in ("fixed","free"):
        observed=result["regimes"][mode]
        assert observed["per_arm"]==72 and len(observed["keys"])==144
        assert observed["noninferior"]==(observed["paired_ci95"][0]>=-0.05)
        for pin in execution["regimes"][mode]["rows"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                first,last=db.execute("select min(started),max(finished) from cells").fetchone()
                clocks.append((first,last,pin))
        native.extend(execution["regimes"][mode]["rows"]+execution["regimes"][mode]["sources"])
    start=min(r[0] for r in clocks)
    stop=max(r[1] for r in clocks)
    assert plan["registered_at"]<=start<=stop<=execution["finished"]
    qualified=all(r["noninferior"] for r in result["regimes"].values())
    assert result["all_noninferior"] is qualified
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    classify(nodes,graph,"TRIAL-I-EVALUATION","PARTIAL" if qualified else "FAIL",
             "The tested model met the noninferiority margin in both regimes; other requirements have separate evidence."
             if qualified else "The complete model configuration did not meet the registered noninferiority margin against no retrieval in every required budget regime. This candidate fails this qualification criterion.",proof)
    return save("model-qualification-030",dict(revision="CR-F2-005",
        candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=plan["candidate"],dataset=[plan["public_metadata"],*[r["parent"] for r in plan["sources"].values()]],
            runner=plan["driver"],raw=[proof,result["program"],plan["source_builder"],*native],
            registered_at=plan["registered_at"],started_at=start,ended_at=stop,
            window_sources=[reg,end,*[p for first,last,p in clocks if first==start or last==stop]],data_origin="SYNTHETIC",
            isolation="Isolated candidate installation; local native receiver with the registered model and unchanged 24 tasks, three seeds and two budget regimes.")))


if __name__=="__main__":
    print(verify())
