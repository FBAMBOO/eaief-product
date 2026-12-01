# Reproduce five isolated Core candidates

For each candidate, identify the subject, raw observations and assertion references from a new test run. The reference calculation uses the nearest-rank percentile and includes all scheduled arrivals in the denominator. The original process-limit failures and PostgreSQL cache observations remain in the controlled evidence archive.

Run the commands below from the repository root. The new workspace accepts synthetic inputs and loopback receipts. For historical reproduction, `$attachments` identifies the two controlled source archives. The inventory pins the Python, Node, database and collector inputs. A mismatch identifies the affected path. The E3 supply inventory identifies the required versions. New output includes receiver observations, database readback and command exit codes.

```powershell
$attachments = Read-Host 'Directory containing the two authorized source archives'
$runRoot = Join-Path $env:TEMP ("eaief-local-" + [guid]::NewGuid())
$inputs = Join-Path $runRoot 'inputs'
python -B -X utf8 labs/core/prepare.py $attachments $inputs
python -B -X utf8 labs/core/pg_install.py "$env:TEMP/eaief-e3-pg-1616/postgresql-16.16-2-windows-x64-binaries.zip" (Join-Path $runRoot 'core-pg')
foreach ($task in 'X-A01','X-A10','X-A02','X-A07','X-A12') {
    & ./labs/core/reproduce.ps1 -Task $task -Inputs $inputs -Out (Join-Path $runRoot $task)
}
```

Each candidate covers only its listed local operations. `runtime_inventories` and `frozen_baseline_coordinates` identify Q11 versions, notices and licenses. Register operating limits, support responsibilities, license applicability and withdrawals separately. Preserve `unknown` for an unobserved audit effect and use an independent connection to verify committed transactions.
