"""Index the later measurements for each of the eight unresolved F4 leaves by actual subject."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

ROOT=OUT.parent
LINKS={
    "TRIAL-I-MODEL":["remediation-040/context-metadata/independent-review.json","remediation-040/identity-catalog-binding/independent-review.json",
                     "remediation-040/identity-catalog-binding/typed-surface-review.json","remediation-040/order-capability/review/joint-disposition.json"],
    "TRIAL-I-EVALUATION":["remediation-040/layout/review.json","remediation-040/order-capability/review/joint-disposition.json",
                          "remediation-040/order-capability/matrix/design-review.json","remediation-040/order-capability/matrix/admission-hold.json",
                          "remediation-040/serialized-source/development/review.json","remediation-040/identity-factor/independent-review.json"],
    "CHECK-P02":["remediation-039/policy-read-024/independent-review.json"],
    "W08-T03":["remediation-037/node-work/buildbot/run/002/propagation-dbt-review.json"],
    "W11-T03":["review/codex-mcp-039.json","review/claude-mcp-039.json"],
    "W12-B17":["review/keyed-withdrawal-037.json","review/prompt-fidelity-035-037.json"],
    "W12-A02":["remediation-040/legacy-os-audit/independent-review.json"],
    "W12-A11":["remediation-039/policy-read-024/independent-review.json","review/keyed-withdrawal-037.json"]}


def verify():
    base=ref(ROOT/"remediation-037/review/open-node-inventory.json");prior=read(checked(base))
    assert set(prior["nodes"])==set(LINKS)
    nodes={}
    for k,paths in LINKS.items():
        previous=prior["nodes"][k]
        fresh=[ref(ROOT/p) for p in paths]
        for link in fresh:checked(link)
        nodes[k]=dict(path=previous["path"],original=previous["original"],criterion=previous["criterion"],
                      prior_evidence=previous["observed"],additional=fresh,remaining=previous["remaining"])
    policy=read(checked(nodes["CHECK-P02"]["additional"][0]))
    assert policy["authorized_read_budget_subcheck_pass"] and not policy["overall_check_closed"]
    legal=read(checked(nodes["W12-A02"]["additional"][0]))
    assert legal["ordinary_read_only_os_witness"]=="PASS" and legal["complete_original_case"]==legal["complete_W12_A02"]=="PARTIAL"
    for pin in nodes["W11-T03"]["additional"]:
        assert read(checked(pin))["nodes"]["W11-T03"]["status"]=="PARTIAL"
    nodes["W11-T03"]["remaining"]="This machine Codex has actually tested four operations, Claude Code has actually tested the service finding. The account numbers, tools, operations and policy versions of the hosting ChatGPT and the rest of the declarations are still to be actually tested by the respective host."
    nodes["W12-A02"]["remaining"]="024 Tables and Windows I/O reviews of legal old packages have been completed. The remaining specific findings, source audits and complete I/O lists are still missing."
    nodes["CHECK-P02"]["remaining"]="024 The policy of a valid read path P95 Achieved. The remaining specified operations, the source of data, decision-making, denial of audit, release and out-of-station observation must remain the same candidate."
    outcome=read(checked(nodes["TRIAL-I-MODEL"]["additional"][-1]))
    if all(x["original"]["noninferior"] for x in outcome["regimes"].values()):
        nodes["TRIAL-I-EVALUATION"]["remaining"]="036/7B The non-feasibility of the two tiers of the original title The lower bounds have been met. The complete variable matrix of the object and the results of the original purpose operation must be completed in accordance with the business and qualification criteria of the new information."
    return immutable(ROOT/"remediation-040/review/open-node-inventory.json",dict(program=ref(Path(__file__).resolve()),
        baseline=base,release_candidate=prior["formal_reference"],nodes=nodes,
        scope="Current reference execution at the eight F4 dependencies. Each subtest is bound to the package, account, operation and data it actually observed."))


if __name__=="__main__":print(verify())
