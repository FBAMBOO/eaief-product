"""Attach separately issued original-card decisions to the current card's evidence."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_business_join_024 as merge
f=merge.f;B=merge.B;ROOT=f.ROOT


def run(paths):
    reviewers={}
    for name in paths:
        p=B.parent/"review"/name
        if p.parent!=B.parent/"review":raise ValueError("Select a review within the controlled audit directory")
        decision=f.read(p)
        assert decision["run_binding"]["candidate"]==f.ref(merge.current.current.PKG)
        for task,value in decision["nodes"].items():
            if not task.startswith("W12-B"):continue
            if task in reviewers:raise ValueError("Overlapping independent original-card decisions: "+task)
            reviewers[task]=(f.ref(p),value)
    assert set(reviewers)=={f"W12-B{i:02d}" for i in range(1,25)}
    report=f.read(merge.OUT/"result.json")
    bounded=B/"benchmark-shards-024"
    for task,card in report["cards"].items():
        n=card["card"];audit,decision=reviewers[n]
        items=[f.ref(bounded/n/(k+".jsonl.gz")) for k in ("fixed","free")]
        items.extend([card["cells"],f.ref(merge.OUT/"result.json"),audit])
        if task=="T-AC-11":items+=card["archived_defensive_scope"]
        doc=dict(node=n,revision="CR-F2-005",candidate=report["candidate"],scope=card["scope"],materials=items,
            measured=card["counts"],decision=decision,source_replay=[report["program"],f.ref(bounded/"result.json")],
            reopen="Resolve each source hash and candidate, open native request/response by matrix cell digest and follow the stated business predicate. The registered separate T02 model and current safety coverage retain explicit scopes.")
        p=ROOT/"evidence"/n/"reference-024-system-005/manifest.json";p.parent.mkdir(exist_ok=True,parents=True)
        if p.exists():assert f.read(p)==doc
        else:p.write_bytes(f.encoded(doc))


if __name__=="__main__":run(sys.argv[1:])
