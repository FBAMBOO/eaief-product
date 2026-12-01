"""Bind isolated F4 proposals to the signed definition and exact accepted product components."""
from incremental_decisions import fingerprint


def bind_candidate(row, card, nodes, states, registry, dag):
    case=card.get("case_spec")
    shard=card.get("benchmark_shard")
    finding=card.get("finding_review")
    systems=card.get("system_cases")
    definition=row["definition_sha256"]
    ref=row["reference"]
    name=row["card_id"]
    conditions=[]
    pinned={}
    for dep in dict.fromkeys([*nodes[name]["deps"],*row["dependencies"]]):
        if dep.startswith("W") and nodes[dep]["kind"] in {"implementation","plan","experiment"}:
            if states[dep]["status"]=="ACCEPTED":
                pinned[dep]=registry["records"][dep]["subject_sha256"]
            else:
                conditions.append("Waited for Independent Audit Build"+dep)
    if case:
        dataset=case["id"]+" · "+case["fixture"]
        oracle=dict(case_id=case["id"],steps=[{"step":v["run_id"],"expected":v["expected_artifact_or_state"]} for v in case["steps"]],
                    negative=case["negative_branches"],final=case["expected_final"])
    elif shard:
        dataset=shard["task_id"]+" · "+str(shard["expected_cells"])+"Fixed variant/seed combination"
        oracle=shard
        conditions.append("Waiting for independent standard answers to the fraction, a name base account and model budget authorization")
    elif systems:
        dataset="Examples of systems used"+",".join(card["system_case_ids"])+";only local synthesis input using a tried adapter"
        oracle=dict(cases=systems,expected=card["acceptance_baseline"],routing=card.get("actor_routing"))
    elif finding:
        dataset="Isolated Synthetic Plugins in the trial product module"+card["finding_id"]
        oracle=dict(review=finding,acceptance=card["acceptance"],tests=card["test_method"])
        if name in {"W12-F20","W12-F21","W12-F22"}:
            conditions.append("Samples awaiting trial on a scene-by-scenario basis, executive versions and independent judgements")
    else:
        dataset=",".join(row["inputs"][:3])
        oracle=dict(acceptance=card["acceptance"],tests=card["test_method"])
        conditions.append("The actual data set, the trial version and the independent determination to be bound")
    if row["enterprise_dependencies"]:
        conditions.append("Business name physical, account and window required"+",".join(row["enterprise_dependencies"]))
    if not pinned:
        conditions.append("Waited for an independent audit to execute the construction of the product")
    binding=registry["binding"]
    # This is a proposed local authorization target. A verified user decision and independent check issue a permit.
    material=dict(environment="EAIEF Project isolation Windows x64 / SIM",tenant="EAIEF Project Synthesis Test Tenant",
                  site=binding["target_id"],source=dataset,account="Codex Locally isolated QA Execute Session / Synthetic testing identity",
                  adapter="EAIEF Triald Product Entry /"+name,operation=row["operation"],adoption_operation=row["operation"],
                  oracle_ref=ref,oracle_sha256=fingerprint(oracle),independent_observer=row["independent_role"],
                  limits="This version of the local synthesis test is only available; all enterprise accounts, real data, production writing and external publication are not included in this licence.")
    target=dict(schema="eaief-isolated-test-target-v1",binding=binding,dag_sha256=dag,node_id=row["node_id"],
                scope_id=row["scope_id"],definition_sha256=definition,
                product_subjects=pinned,oracle=oracle,manifest=material)
    return dict(eligible=not conditions and row["status"] in {"AWAIT_AUTHORITY","ACCEPTED"},conditions=conditions,target=target,
                target_sha256=fingerprint(target),source=dataset,oracle_summary=case["expected_final"] if case else card["acceptance"])
