# Synthetic acceptance replay

Run from the repository root with verified reference inputs, isolated PostgreSQL, a pinned interpreter and a local model. Each execution writes to a new output path. Register the candidate and input digests with its result matrix.

```powershell
$simPython = Join-Path $env:TEMP 'e3q11a/service/python.exe'
& $simPython -I -B -X utf8 tests/system/acceptance/synthetic/gate_context.py evidence/replay-gate
& $simPython -I -B -X utf8 tests/system/acceptance/synthetic/knowledge_controls.py .runtime/verified evidence/replay-knowledge
& $simPython -I -B -X utf8 tests/system/acceptance/synthetic/catalog_revisions.py evidence/replay-catalog
& $simPython -I -B -X utf8 tests/system/acceptance/synthetic/claim_trace.py evidence/replay-trace
python -B -X utf8 tests/system/acceptance/synthetic/replay_components.py evidence/replay-components
python -B -X utf8 tests/system/acceptance/synthetic/reconcile_matrix.py evidence/replay-ac-matrix.json --final
```

`eaief.context.description.describe(service, ref, stage)` constructs a description of assumptions, evidence and unresolved gaps from the current base context and task-scoped exceptions. `eaief.context.revisions.compare(service, old_ref, old_package, new_ref)` compares a previously held package with the currently authorized package and returns changed reference versions and selection reasons. `eaief.context.source_order.SourceOrderedContext` presents reopened sources in a consistent order.

`KnowledgeConsumers.read_for_task` registers the knowledge versions actually used. `recheck_task` revalidates every required version. `disclosures` reads committed receiver disclosures under current audit permissions. Verify receipt time, purpose, digest, revocation, legal holds and cleanup independently against the receiver database.

`ClaimTraceReader(SQLiteTraceStore(path, token)).read(task, claim_id)` uses a read-only snapshot to verify the original version, provider and SHA-256. A trusted custodian provisions the archive and read scope defined in `src/eaief/audit/claim_archive.sql`. Leave internal model messages and unobservable usage unset.

```powershell
& $simPython -I -B -X utf8 tests/benchmark/enterprise/synthetic_holdout.py evidence/W12-H01/replay-new --source-order
& $simPython -I -B -X utf8 tests/benchmark/enterprise/rehearse_dual_rating.py evidence/W12-H01/replay-new evidence/W12-H01/replay-dual
python -B -X utf8 tests/benchmark/enterprise/review_sim_ledgers.py evidence/isolated-development/20261130 evidence/replay-matrix-readback.json --require-transfers
& $simPython -I -B -X utf8 tests/benchmark/enterprise/review_claim_matrix.py evidence/isolated-development/20261130/claim-trace-001 evidence/replay-trace-readback.json
```

Seal new H01 examples before publishing unlabeled tasks to the three native measurement paths. Open labels only after predictions and receiver receipts are fixed, then calculate intervals by task cluster. The dual-rating exercise uses independent synthetic keys. Enterprise scoring requires the Q06 protocol, a controlled holdout set, two business reviewers and an adjudicator.
