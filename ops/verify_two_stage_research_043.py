"""Bind the origin and delivery studies to the same observed retrieval failure."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    base=OUT.parent
    area=base/"remediation-043/research-practice"
    history=ref(base/"remediation-042/research-link.json")
    old=ref(area/"rule-at-042.md")
    current=ref(area/"rule-at-043.md")
    assert old["sha256"]==read(checked(history))["rule"]["sha256"]
    assert "In error link" in checked(current).read_text(encoding="utf-8")
    cause=ref(base/"remediation-040/identity-factor/independent-review.json")
    index=ref(base/"remediation-041/row-index/upstream-review.json")
    score=ref(base/"remediation-041/identity-regression/meaning-review.json")
    project=base/"remediation-043/retrieval-projection"
    origin=[ref(project/"upstream-langchain/report.json"),ref(project/"preflight/review.json"),ref(project/"strict-source/review.json")]
    outlet=[ref(base/"remediation-042/post-generation/upstream-guardrails/review.json"),
            ref(base/"remediation-042/post-generation/identity-replay/001/independent-review.json"),
            ref(base/"remediation-043/claim-lifecycle/upstream/review.json"),
            ref(base/"remediation-043/claim-lifecycle/independent/review.json")]
    assert read(checked(origin[1]))["verified"]
    assert read(checked(outlet[-1]))["passed"]=={"042":9,"043":12}
    stats=read(checked(outlet[1]))["statistics"]["041"]["cells"]
    wrong=[r for r in stats if r["arm"]=="D_full" and r["state"]=="other_pair"]
    assert len(wrong)==2 and all(r["n"]==18 and r["raw_correct"]==0 and r["unsupported_substantive_delivered"]==0 for r in wrong)
    return immutable(area/"paired-research.json",dict(program=ref(Path(__file__).resolve()),earlier_registration=history,
        earlier_instructions=old,current_instructions=current,trigger=score,causal_observations=cause,
        origin=dict(method="Preserve the authorized source and expose exact eligible evidence to the native generator. Compare unmodified raw answers by budget.",
                    existing=index,studies=origin,model_performance="The preflight establishes input scope only. Score real model output separately."),
        delivery=dict(method="Check the generated assertion against current evidence before release. Preserve valid positive controls and measure withheld answers.",
                      studies=outlet),nodes=["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]))


if __name__=="__main__":
    print(verify())
