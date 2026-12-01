"""Bind the independently recalculated two-budget criterion to the exact installed build."""
from contextlib import closing
from importlib import import_module
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save


def verify(version):
    assert version in ("031","032")
    grader = import_module("verify_system_retrieval_gate_"+version)
    proof = grader.verify()
    result = read(checked(proof))
    registration, sealed = result["registration"], result["sealed"]
    plan, end = read(checked(registration)), read(checked(sealed))
    candidate = ref(OUT.parent/("release-"+version)/"candidate/EAIEF-REF.zip")
    assert plan["candidate"] == end["candidate"] == result["candidate"] == candidate
    assert end["registration"] == registration and result["margin"] == -0.05
    files, clocks = [], []
    for mode in ("fixed","free"):
        panel, segment = result["regimes"][mode], end["regimes"][mode]
        assert panel["per_arm"] == 72 and len(panel["keys"]) == 144 and len(panel["paired_ci95"]) == 2
        assert panel["noninferior"] == (panel["paired_ci95"][0] >= -0.05)
        files.extend(segment["rows"] + segment["sources"])
        for pin in segment["rows"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                first,last = db.execute("SELECT min(started),max(finished) FROM cells").fetchone()
            clocks.append((first,last,pin))
    start = min(first for first,_,_ in clocks)
    stop = max(last for _,last,_ in clocks)
    assert plan["registered_at"] <= start <= stop <= end["finished"]
    passed = all(result["regimes"][m]["noninferior"] for m in ("fixed","free"))
    assert passed == result["all_noninferior"]
    graph = {r["id"]:r for r in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes = {}
    message = ("The installed candidate met the prespecified overall noninferiority criterion in both budgets. Other evaluation criteria have separate evidence."
               if passed else "The installed candidate missed the prespecified overall noninferiority criterion in one or both budgets.")
    classify(nodes,graph,"TRIAL-I-EVALUATION","PARTIAL" if passed else "FAIL",message,proof)
    return save("model-qualification-"+version,dict(revision="CR-F2-005",
        candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=registration,execution=sealed,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=candidate,dataset=[plan["public_metadata"],*[r["parent"] for r in plan["sources"].values()]],
            runner=plan["driver"],raw=[proof,result["program"],plan["source_builder"],*files],
            registered_at=plan["registered_at"],started_at=start,ended_at=stop,window_sources=[registration,sealed,
                *[pin for first,last,pin in clocks if first==start or last==stop]],data_origin="SYNTHETIC",
            isolation="Cold-installed candidate, local registered model, 24 original tasks, three seeds and two unchanged budgets.")))


if __name__=="__main__":
    print(verify(sys.argv[1]))
