# Budgets

A budget belongs to a tenant, a task, or a named stage of a task. Each consumed dimension needs a limit at one or more levels. Declare unlimited explicitly to track usage without a cap. Calls, bytes, seconds and tokens use integers. Cost uses an exact decimal and its currency.

Create a budget before its scope starts consuming that dimension. Once that scope has a reservation, creating an additional budget for it is refused. Use the authorised `admin.budget.change` operation to append a revision to an existing budget. Its owner, level, stage, dimension and unit stay fixed. The new limit or unlimited setting applies to future admissions. Existing holds and spend carry forward, and each grant retains the budget revisions that admitted it.

Admission compares spend plus open reservations plus the proposed bound to every configured limit in one database transaction. Settlement books actual or estimated usage, or the entire reserved amount labelled unknown. A reservation whose bound was exceeded keeps that fact and the event records its bound. A budget is over its limit only while spend plus open reservations exceeds its current limit. An administrator may lower the limit below usage. Existing grants remain valid. A later request succeeds when it fits all current limits.

Expiry releases an open hold once. A late settlement still books the observed spend and records that it was late.
