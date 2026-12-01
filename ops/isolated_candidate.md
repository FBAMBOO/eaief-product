# EAIEF synthetic development candidate

The candidate runs the synthetic workspace on a provisioned Windows workstation. Business actions use loopback services or synthetic sources. `inventory.json` binds package members to SHA-256 digests. Site deployment requires a separately reviewed subject and an approved window.

## Start the workspace

Extract the package into a new directory and open PowerShell there. Historical byte-for-byte reproduction requires the two controlled baseline archives. Set their locations explicitly.

```powershell
$plan = Read-Host 'Path to the authorized development plan archive'
$baseline = Read-Host 'Path to the authorized engineering baseline archive'
python -I -B ops/unpack.py $plan $baseline .runtime/verified
./ops/open_workspace.ps1 -IsolatedDevelopment
```

For workspace dependencies and launch modes, see the [workspace candidate guide](../integrations/20261130/context-inspector/README.md).

The launcher creates a one-time local session. The browser exposes the views available to the synthetic role. Keep the process running until the session ends, then press Ctrl+C. The reference environment includes Windows x64 service Python, PostgreSQL, dbt, DuckDB, ReportViewer and report validation components. Configure those paths on the destination workstation.

## Business queries and controlled reassignment

The [analysis guide](../integrations/20261130/analysis-workspace/README.md) covers synthetic data creation, queries and verification. The reassignment example creates a temporary work order and separate synthetic request, approval, execution and observation roles.

```powershell
$service = Join-Path $env:TEMP 'e3q11a/service/python.exe'
& $service -I -B -X utf8 integrations/20261130/work-orders/transfer.py --order W-100 --from-team B --to-team A
```

The command returns receipts for the initial and repeated submission, plus the team and revision read back from the business source.
