"""Internal synthetic gate orchestration, with separate trusted floor, proposals and evidence."""
from copy import deepcopy


def stage_gate(engine, env, model_ids=(), validated_registry=None, submitted_floor=None):
    catalog=validated_registry or {}
    additions=[]
    for name in dict.fromkeys(model_ids):
        entry=catalog.get(name)
        if (not entry or entry.get("verified") is not True or entry.get("tenant")!=env["binding"].tenant
                or entry.get("epoch")!=env["binding"].epoch or entry.get("rule",{}).get("id")!=name):
            return {"decision":"Blocked","reason":"unverified_proposed_obligation","gaps":[{"requirement":name}]}
        additions.append(deepcopy(entry["rule"]))
    if submitted_floor is None:
        return engine.evaluate(**env,dynamic=additions)
    # A caller proposing an explicit floor must supply the frozen definitions in full.
    return engine.evaluate(**env,dynamic=additions,proposal=list(submitted_floor)+additions)


def discover_rounds(discover,action,jurisdiction,first_rules,supplemental_rules,facts,catalog):
    """Both rule lists are normalized source-authorized fixtures. No gold reaches this function."""
    first=discover(action,jurisdiction,first_rules,facts,catalog)
    final=discover(action,jurisdiction,[*first_rules,*supplemental_rules],facts,catalog)
    return {"first":first,"final":final,"supplemented":sorted(set(final["required"])-set(first["required"])),
            "retired_after_specific_rule":sorted(set(first["required"])-set(final["required"]))}
