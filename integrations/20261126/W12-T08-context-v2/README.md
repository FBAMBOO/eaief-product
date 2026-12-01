# CAP-04 resource comparison within one task

A resource requester opens a U01 task and uses U05 to compare cost, available capacity, budget and counterevidence. Expand `context_chain` to inspect the source and reasoning records bound to that task.

Start the service from a PowerShell window at the repository root.

```powershell
$run = Join-Path $env:TEMP 'e3q11a/service/python.exe'
$folder = 'integrations/20261126/W12-T08-context-v2'
& $run -I -B -X utf8 "$folder/launch.py" serve --validator-python (Get-Command python).Source
```

Open a second PowerShell window in the same checkout. Select `capacity-morning` and request the plan impact and resource comparison.

```powershell
$run = Join-Path $env:TEMP 'e3q11a/service/python.exe'
$folder = 'integrations/20261126/W12-T08-context-v2'
& $run -I -B -X utf8 "$folder/launch.py" open --actor resource-requester --view U05
```

The same service also supports CLI queries and actions.

```powershell
& $run -I -B -X utf8 "$folder/launch.py" query --actor resource-requester --view U05
$request = Join-Path $env:TEMP 'eaief-cap04-impact-request.json'
[IO.File]::WriteAllText($request,'{"operation":"impact","record_id":"capacity-morning","revision":1,"parameters":{}}')
& $run -I -B -X utf8 "$folder/launch.py" action --actor resource-requester --view U05 --request $request
```

In the example, cross-training costs 12 and leaves 4 synthetic work hours uncovered. Additional shifts cost 18 against a budget of 16. The native decision gate records both capacity and fairness obligations.

### Engineering review and acceptance

The engineering regression uses PostgreSQL 16, the native tokenizer, synthetic materials and a local Chrome installation. It creates a temporary database, random ports and a Windows-protected session file, then cleans them up. Supply an output directory that does not exist yet.

```powershell
& $run -I -B -X utf8 "$folder/regression.py" (Get-Command python).Source "$env:TEMP/eaief-cap04-engineering-$(New-Guid)"
```

The original build manifest bound the launcher, product archive and 126 inherited components. Its `policy-definition.json` was derived from the verified dependency graph. Historical workspace observations remain in the originating workspace. Create a new manifest and observations for an English candidate.

A formal CASE-04 rerun requires an active authorization bound to the same candidate and `retest-protocol.json`, followed by dispatch admission. The driver records the execution window, 21 frozen steps, raw observations, assertions and differences. Independent review determines the disposition.

```powershell
& $run -I -B -X utf8 "$folder/retest.py" (Get-Command python).Source "$env:TEMP/eaief-case04-permitted-$(New-Guid)"
```
