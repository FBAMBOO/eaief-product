# W09 business execution contract integration

The third internal build was identified by its manifest. Its launcher verified the archive and each member before extracting them to a new temporary directory. Builds 001 and 002 were earlier preparations. Create and identify a new English build before claiming acceptance.

## Recalculation and engineering checks

Run these commands in PowerShell from the repository root. Supply three fresh output paths.

```powershell
$trial = Join-Path $env:TEMP ('eaief-w09-' + [guid]::NewGuid().ToString('N'))
$py = Join-Path $env:TEMP 'e3q11a/service/python.exe'
$pg = Join-Path $env:TEMP 'eaief-dev-51fad9a6/core-pg/pgsql/bin'
$integration = 'integrations/20261126/W12-T09'
$manifest = "$integration/build-003/manifest.json"
& ./.venv/Scripts/python.exe -I -B -X utf8 "$integration/build.py" "$trial/build"
& $py -I -B -X utf8 "$integration/verify.py" $manifest .runtime/verified $pg "$trial/engineering"
& $py -I -B -X utf8 "$integration/independent_platform.py" $manifest .runtime/verified $pg "$trial/independent"
```

The business entry point is `eaief.execution.Broker.submit`. The source owner registers an immutable `ActionIntent` with `adopt`, then obtains the M09 record and source approval for that exact request. In one database transaction, the source checks the adopted contract, current authority, target version, operation, quantity, principal and idempotency key. W09-T02 calls `Reconciler.reconcile` through a new client. The source receipt determines the final state. W11-T01 and W11-T02 cover the authorized `read_operation` across four transports and three control modes using the same source record.

Historical verification comprised 31 engineering checks and 37 independent checks. Mismatched approved quantities were rejected. A matching change produced one source receipt, and an independent read-only connection witnessed the quantity and revision. Repeat these checks on the English candidate.

## Rerun CASE-05 for a newly authorized build

Use the entry point in `retest-protocol.json`. Authorization must cover the same build, protocol, environment, operation and execution window. The driver checks the registration at startup and shutdown. Track internal remediation and formal retesting separately.

```powershell
& $py -I -B -X utf8 "$integration/retest.py" .runtime/verified $pg "$trial/formal-case05"
```

`expected.json` defines 21 steps, four negative paths and the card's success criteria. The driver writes its scenario trace to `scenario/` and independent source controls to `contract-controls/`. `comparison.json` checks 12 fields linking the `ActionIntent`, approval request and source receipt. Unobserved steps and evidence gaps remain explicit. An interrupted run retains completed receipts for independent review.

## Dependencies and scope

W09-T02 and W11-T01 directly depend on W09-T01. W11-T02 depends on both paths. CASE-05 also depends on W12-T02, W12-T03, W07-T03 and the applicable authorization. In the original inventory, 17 authorizations overlapped possible downstream W09 subjects. Each new build requires evidence for its particular operations.
