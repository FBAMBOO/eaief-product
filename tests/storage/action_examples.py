"""English rows used by the tenant-boundary and query-plan tests for migration 0011."""


def action_fields(table, index):
    if table == "action_recovery":
        return dict(
            execution=f"execution-{index}",
            state="submitted",
            lease_expires=index,
            compensation_claim=f"original-{index}",
        )
    return dict(
        relation="plan",
        owner=f"task-{index // 2}",
        sequence=index % 2 + 1,
        kind="plan",
        identifier=f"plan-{index}",
        revision=1,
        document=b"{}",
        digest="sample",
    )
