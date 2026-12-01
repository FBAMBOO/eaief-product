"""Update the eight F4 dependency records with subject-specific evidence from the current round."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041"
LINKS={
    "TRIAL-I-MODEL":["row-index/upstream-review.json","weight-comparison/native-review.json","identity-14b/review.json","cross-host-handoff/audited-review.json","host-epoch/001/independent-review.json"],
    "TRIAL-I-EVALUATION":["row-index/original-causes.json","identity-regression/meaning-review.json","row-index/joint-review.json","weight-comparison/native-review.json","identity-14b/review.json"],
    "CHECK-P02":["specialist-equivalence/review.json"],
    "W08-T03":[],
    "W11-T03":["claude-protocol/003/receiver-review.json","cross-host-handoff/audited-review.json","host-epoch/001/independent-review.json"],
    "W12-B17":["specialist-equivalence/review.json"],
    "W12-A02":["specialist-equivalence/review.json","legacy-file-trace/independent-review.json"],
    "W12-A11":["specialist-equivalence/review.json"]}


def verify():
    parent=ref(OUT.parent/"remediation-040/review/open-node-inventory.json")
    base=read(checked(parent))
    assert set(base["nodes"])==set(LINKS)
    nodes={}
    for node,files in LINKS.items():
        old=base["nodes"][node]
        latest=[ref(AREA/n) for n in files]
        for pin in latest:
            checked(pin)
        nodes[node]=dict(criterion=old["criterion"],prior=old["additional"],latest=latest,remaining=old["remaining"])
    cross=read(checked(read(AREA/"cross-host-handoff/audited-review.json")["assessment"]))
    assert cross["outgoing_handoff_attempts"]==2 and cross["receiver_rows"]==1
    physical=read(AREA/"legacy-file-trace/independent-review.json")
    assert physical["legal_read_file_io"]=="PASS" and physical["complete_original_case"]=="PARTIAL"
    targets=ref(OUT.parent/"remediation-037/node-work/named-targets/named-sit-and-isolation.json")
    assert len(read(checked(targets))["material_rows"])==33
    nodes["W08-T03"]["latest"]=[targets]
    nodes["W11-T03"]["remaining"]="Practically tested Four C1 operations, cross-client interfaces, renewal of authorization, narrowing and transmission switching for local Claude Code and Codex. The host 's account number and tool for the declaration still lacks the corresponding host ' s capacity, metrology and strategy version of evidence."
    nodes["W12-A02"]["remaining"]="024 valid old package reading and preview verified by database file. Original N The rest of the ad hoc assertion is still missing from the source and result observations that match the current build."
    return immutable(AREA/"review/open-node-inventory.json",dict(program=ref(Path(__file__).resolve()),
        predecessor=parent,formal_reference=base["release_candidate"],nodes=nodes,
        scope="Measured isolated coverage of the eight current dependencies and their retained signed criteria. Each assessment is limited to the named asset, environment and operation."))


if __name__=="__main__":
    print(verify())
