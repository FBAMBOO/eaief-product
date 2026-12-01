# CAP-04 resource comparison workspace

This isolated component adds a read-only comparison to the workspace. From a U01 task, the resource requester opens U05 to compare cost, added capacity, unmet demand, budget feasibility and counterevidence. The requester retains the business decision. Existing roles and public interfaces continue to govern U05 queries, engineering plans, action drafts and independent review.

Start the service from a PowerShell window at the project root. It uses a local loopback service, synthetic inputs and a dedicated Windows-protected session file.

```powershell
$resourceRuntime = Join-Path $env:TEMP 'e3q11a/service/python.exe'
& $resourceRuntime -I -B -X utf8 integrations/20261126/W12-T08/launch.py serve --validator-python (Get-Command python).Source
```

Leave that window open. Use a separate PowerShell window for the resource session.

```powershell
$resourceRuntime = Join-Path $env:TEMP 'e3q11a/service/python.exe'
& $resourceRuntime -I -B -X utf8 integrations/20261126/W12-T08/launch.py open --actor resource-requester --view U05
```

Select `capacity-morning` and open the plan impact and resource alternatives view. The CLI exposes the same action.

```powershell
$resourceEntry = 'integrations/20261126/W12-T08/launch.py'
& $resourceRuntime -I -B -X utf8 $resourceEntry query --actor resource-requester --view U05
$resourceCommand = Join-Path $env:TEMP 'eaief-capacity-comparison.json'
[IO.File]::WriteAllText($resourceCommand, '{"operation":"impact","record_id":"capacity-morning","revision":1,"parameters":{}}')
& $resourceRuntime -I -B -X utf8 $resourceEntry action --actor resource-requester --view U05 --request $resourceCommand
```

U01 reads back the request and source digest. U05 calculates each alternative. In the sample, cross-training costs 12 and leaves a gap of 4. Additional shifts cost 18 against a budget of 16. Revocation denies the comparison. A change to the source bytes requires rebinding the task to the new version. Ctrl+C shuts down the service and removes its temporary database and session file.

Use `--source-db` to select another local synthetic SQLite source that implements the `current_sources` schema in `overlay.py`. The test principal is `site_east/resource-requester`. The service reads active tasks and current source bodies. Specify the same custom `--session-file` when invoking `open`, `query` or `action`.

### Build and review

`pack.py` checks the original approval, independent receipt, technical candidate and upstream versions before producing `overlay.zip` and `build.json`. The launcher verifies inherited components when loading the package. Identical approved inputs reproduce identical digests. Historical input packages are supplied separately.

The engineering regression exercises the workspace, CLI, Chromium, a local source, dbt and ReportViewer.

```powershell
& $resourceRuntime -I -B -X utf8 integrations/20261126/W12-T08/regression.py (Get-Command python).Source (Join-Path $env:TEMP ('eaief-cap04-qa-' + [guid]::NewGuid()))
```

### CASE-04 acceptance rerun

`retest.py` checks the F4 authorization for the candidate before launching the frozen prompt from U01. It records 21 steps covering both options, tighter and missing budgets, counterevidence and the boundary of human decision-making. Reassess the M04 sufficiency report and M05 evidence for the English build.
