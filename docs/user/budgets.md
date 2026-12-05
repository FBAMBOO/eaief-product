# Budgets

A budget belongs to a tenant, a task, or a named stage of a task. Each consumed dimension needs a limit at one or more levels. Declare unlimited explicitly to track usage without a cap. Calls, bytes, seconds and tokens use integers. Cost uses an exact decimal and its currency.

Create a budget before its scope starts consuming that dimension. Once that scope has a reservation, creating an additional budget for it is refused. Use the authorised `admin.budget.change` operation to append a revision to an existing budget. Its owner, level, stage, dimension and unit stay fixed. The new limit or unlimited setting applies to future admissions. Existing holds and spend carry forward, and each grant retains the budget revisions that admitted it.

Admission compares spend plus open reservations plus the proposed bound to every configured limit in one database transaction. Settlement books actual or estimated usage, or the entire reserved amount labelled unknown. A reservation whose bound was exceeded keeps that fact and the event records its bound. A budget is over its limit only while spend plus open reservations exceeds its current limit. An administrator may lower the limit below usage. Existing grants remain valid. A later request succeeds when it fits all current limits.

Expiry releases an open hold once. A late settlement still books the observed spend and records that it was late.

## Budgeting an enrichment round

Configure limits with `BudgetLedger.configure` for the tenant, task or named task stage. Supply a unit for every dimension, including an explicit currency for cost. Use `reserve` with the task, stage, complete set of upper bounds and expiry. Use `settle` with the reservation identifier and a `BudgetObservation`, and `expire` with the identifier when the hold reaches expiry. Read the current held and spent quantities with `balance`. Each change uses the caller's context and records its receipt.

The enrichment planner supplies its deployment's upper bounds after duplicate plans have been removed. The ledger reserves all declared dimensions against all configured levels before the first retrieval. A refusal spends nothing and enters no retrieval adapter. A completed round atomically settles its dimension observations. The run sums each dimension and unit separately for each basis. For example, two rounds observing three estimated tokens each report six estimated tokens. Two unmeasured reads with a nine-byte reservation each report eighteen bytes booked as unknown. An adapter can report an actual amount above its reservation. The ledger records the full observed amount and the overrun.

For an interrupted operation, inspect its durable reservations. An unexpired open hold still counts at each level. Expiry releases it once. If a measurement arrives later, settlement records the late usage and updates the balance. The loop records a normal stop only after reaching a declared stop condition.
