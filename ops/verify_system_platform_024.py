"""Recompute native 024 platform and source observations against the original isolated criteria."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retests import OUT,ref,checked,read,save,source,reports,hosts


def verify(folder):
    folder=Path(folder).resolve()
    reg,end=ref(folder/"registration.json"),ref(folder/"end.json")
    plan,execution=read(checked(reg)),read(checked(end))
    install=read(OUT/"installed-reference-024.json")
    candidate=install["candidate"]
    assert execution["outcome"]=="OBSERVED" and execution["registration"]==reg
    assert plan["candidate"]==candidate["sha256"] and plan["inputs"]["candidate"]==candidate
    assert plan["baseline_sha256"]==install["baseline"] and plan["created_at"]<=plan["from"]<=execution["started_at"]<=execution["ended_at"]<=plan["until"]
    original=read(checked(plan["prior_protocol"]))
    assert original["expected"]==plan["expected"] and original["inputs"]["dataset"]==plan["inputs"]["dataset"]
    for value in plan["inputs"].values():
        checked(value)
    node=plan["operation"]
    assert folder.parent.name==node
    if node=="CHECK-P02":
        findings=source(folder,plan,execution)
    else:
        findings={"W08-T03":reports,"W11-T03":hosts}[node](folder)
    raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f.name not in ("registration.json","end.json")]
    return save("platform-024-"+node,dict(revision=plan["revision"],candidate_sha256=install["baseline"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=findings,
        run_binding=dict(candidate=candidate,dataset=plan["inputs"]["dataset"],runner=plan["inputs"]["runner"],raw=raw,
                         registered_at=plan["created_at"],started_at=execution["started_at"],ended_at=execution["ended_at"],
                         window_sources=[reg,end],isolation=plan["isolation"],data_origin=plan["data_origin"])))

if __name__=="__main__":
    print(verify(sys.argv[1]))
