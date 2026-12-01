# Synthetic productivity analysis and policy queries

Run the following PowerShell commands from the repository root. The example creates local SQLite fact tables, a metric catalog and a policy corpus. Each query runs in a separate temporary workspace and returns JSON.

```powershell
$svc = Join-Path $env:TEMP 'e3q11a/service/python.exe'
$analysis = 'integrations/20261130/analysis-workspace/workspace.py'
$sample = Join-Path $env:TEMP ('eaief-analysis-' + [guid]::NewGuid())
& $svc -I -B -X utf8 $analysis example $sample
& $svc -I -B -X utf8 $analysis productivity --database "$sample/facts.sqlite" --metric-catalog "$sample/metric.json" --cutoff 20
& $svc -I -B -X utf8 $analysis rules --corpus "$sample/rules.json" --department Operations --term case-review --as-of 2026-11-15
```

**Productivity query.** Point `--database` at a synthetic database containing `work_fact(work_id,employee_id,work_date,work_mode,units)`, `time_fact(time_id,employee_id,work_date,work_mode,hours)` and `employee_dim(employee_id,team,valid_from,valid_until)`. Dates use `YYYY-MM-DD`; dimension validity includes the start date and excludes the end date. `productivity.v2` compares October and November 2026 through the same cutoff day (1–20). It binds a source snapshot, aggregates output and hours separately at employee-day grain, verifies team membership and aggregates by month and team. `analysis` reports productivity for both periods, the within-team contribution and the contribution from changes in the distribution of hours. The synthetic example yields 6, 4, −1 and −1. A missing metric or a grain mismatch yields `blocked` or `gap` and exit code 2.

**Other periods.** Supply two ascending months and a cutoff valid in both. The example below compares the first 29 days of December 2023 and February 2024. Provide synthetic output, hours and effective team membership for both periods. The service binds the periods, cutoff and watermark to a temporary read-only plan, verifies the registered SQL against an independent employee-day aggregation and reads the watermark again. An invalid cutoff, missing facts or missing membership yields `gap`.

```powershell
& $svc -I -B -X utf8 $analysis productivity --database '.\my-synthetic-facts.sqlite' --metric-catalog "$sample/metric.json" --months 2023-12 2024-02 --cutoff 29
```

**Reference catalog.** The example catalog can serve as a template. The program registers a read-only metric for the specified periods, cutoff and source path. To pin a version, provide a catalog with `profile` and `watermark`. Use the returned `metric_profile` to identify the metric, periods, cutoff, source and version. The watermark is the independently verified SHA-256 of the source snapshot. A scope or snapshot mismatch blocks execution. A relocated source needs a catalog bound to its new location.

**Preaggregated observations.** Use `decompose` for synthetic observations independently verified at month-and-team grain. Supply `months` and `rows`. Each row contains the month, team, output, production hours and rate. The program checks membership across months, duplicate keys, denominators and rates. It returns the decomposition and the input file's SHA-256 under `provided monthly team observations`.

```powershell
'{"months":["2027-01","2027-02"],"rows":[["2027-01","North",9,3,3],["2027-02","North",10,2,5]]}' |
  Set-Content -Encoding ascii "$sample/monthly.json"
& $svc -I -B -X utf8 $analysis decompose --observations "$sample/monthly.json"
```

**Policy queries.** Supply a synthetic JSON corpus with `--corpus`, following the generated `rules.json`. Each document has a unique key, department, term, validity dates, text and type (`rule`, `exception` or `decision`). An isolated M13 lifecycle registers the inputs. A read-only principal retrieves documents in scope as of the requested date. The response identifies applicable rules, exceptions, prior decisions and source digests. Conflicting active rules remain unresolved.

**Training advice.** `advice` retrieves the DEL-07 metric policy, earlier report definition and metric owner's ruling for the specified department, version and date. A pinned local model drafts an answer. Before delivery, the program rechecks all three M13 sources and current permissions. `final` includes line and digest references. Unverified rules, authorizations, dates or historical differences yield a pending-verification result and exit code 2. The synthetic example uses 24 November 2026 as its observation date.

```powershell
& $svc -I -B -X utf8 $analysis advice --as-of 2026-11-24
```

The full business workflow has 21 steps, including controlled denial paths. Generate new CASE-01 and CASE-02 observations for the English candidate.


**Matrix drafts.** Run the following command to inspect the independent business result and the model draft for a verified key. Supported tasks are `T01`, `T02`, `T-AC-01` and `T-AC-09`. Each key has one independent query and two draft forms (`matrix` and `matrix-concise`). `business_observation` contains the numeric or policy evidence. `model_draft` contains the original answer from that run.

```powershell
python -X utf8 integrations/20261130/analysis-workspace/read_matrix.py --task T02 --variant D_full --seed 42 --round matrix
```

## Review a selected-period query

A query using `--months` saves a receipt before delivery. The default is a per-user local SQLite file. Use `--evidence-store` or `query_periods(..., evidence_store=...)` for a controlled location. Apply OS access controls. The archive contains in-scope aggregates, native plans, versioned context, source identities, gates and SQL. Each physical fact table is represented by its digest and row count.

```powershell
$result = & $svc -I -B -X utf8 $analysis productivity --database "$sample/facts.sqlite" --metric-catalog "$sample/metric.json" --months 2026-10 2026-11 | ConvertFrom-Json
& $svc -I -B -X utf8 $analysis productivity-evidence $result.execution_evidence.sha256
```

Each execution has its own content digest. Use that digest for review in another process. The `reference` and `context` fields are version references within the original source session.

Version 2 receipts retain the original inputs for the semantic context digest, the authorized catalog version and the metric witness. An independent reviewer can recalculate directly from the archive. A version 1 receipt remains readable under its original digest.
