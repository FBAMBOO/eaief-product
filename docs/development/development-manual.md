# EAIEF 3 development manual

Binding for every work package. Read together with `docs/architecture/architecture.md`,
`docs/acceptance/acceptance-framework.md` and `docs/development/work-packages.md`.

## 1. Roles

| Role | Responsibility |
|---|---|
| Architect | Owns the design, work packages and acceptance decisions; approves or rejects each pull request; authorises merges |
| Developer | Implements one work package at a time on a branch; writes the tests; opens the pull request with an execution report |
| Reviewer | Reviews each pull request independently; reruns the suite; files a review report |

## 2. Workflow

1. Start from current `main`. Branch name `wp/NN-short-name`.
2. Implement only the scope of the work package. If the design is wrong or incomplete, stop and report the
   issue with a proposed change; do not silently diverge. Small deviations may be made if they are listed under
   "Deviations" in the execution report with the reason.
3. Commit in small logical steps with imperative subject lines. Never commit secrets, site data, model
   weights, databases or generated evidence.
4. Before opening the pull request run locally: `ruff check`, `ruff format --check`, `mypy`, `pytest` (all
   non-container suites), and the container suites when Docker is available. State plainly in the report which
   were run and which were not.
5. Open one pull request per work package, titled `WP-NN: <title>`. The description is the execution report
   (section 6). Do not merge; the Architect authorises the merge.
6. Remediation happens on the same branch and pull request. Each remediation push adds a short note mapping
   every remediation item to the commit that addresses it.

## 3. Engineering standards

- Python 3.11+. Full type annotations; `mypy --strict` on `src/eaief`. No `Any` in public signatures of
  `kernel`, `model` and `ports`.
- Layering rules of architecture section 3 are enforced by a contract test. Product code never imports from
  `tests`, `datasets` or `legacy`.
- No platform-specific code in core. Platform differences live behind a port or in `kernel/platform.py` with
  tests on both supported operating systems.
- No hard-coded hosts, ports, paths, model names, tenant names, version pins or digests in product code.
  Everything environment-specific comes from configuration.
- Every service method takes a `RequestContext` and passes a policy enforcement point before touching data.
- Every mutating operation is idempotent under its idempotency key and emits its catalogued events through the
  outbox in the same transaction.
- Errors are raised as `eaief.kernel.errors` types with a stable problem code. No silent fallback: an
  unsupported situation is an explicit error or an explicit `unknown`, never a default value.
- Names describe function. No numeric suffixes, `v2` twins or `reviewed_*` copies; change the one
  implementation and rely on version control.
- Public functions and classes have docstrings that state behaviour and failure modes. Comments explain why,
  not what.
- Dependencies: add only with a recorded licence (permissive: MIT, BSD, Apache-2.0, ISC, PSF) in `docs/development/third-party.md`. Copyleft and source-available licences need the Architect's approval. An approval is recorded as an entry in `docs/development/licence-exceptions.toml` naming the distribution, the licence, the permitted scope and the pull request comment carrying the decision; the dependency gate honours only those entries. Optional integrations go in extras and are imported lazily.
- Reuse from `legacy/`: algorithms may be re-homed when they are rewritten to these standards and covered by
  new tests. Do not import, wrap or copy legacy modules wholesale.
- Reuse from open-source projects: study the approach and cite the repository and tagged version in the pull
  request. Copy code only when the licence permits it, and then keep the notice.

## 4. Testing standards

- Tests are `pytest` tests discovered from the repository root, with no positional arguments and no
  dependence on files outside the repository.
- New behaviour comes with unit tests; new boundaries with integration tests; new acceptance scope with
  acceptance cases marked `ac` and `case`.
- Every gate, check or refusal path is tested with both a case it must stop and a valid positive control it
  must let through.
- Tests use the controllable clock, the scripted model provider and seeded generators. No sleeps for
  synchronisation, no network access outside containers started by the test.
- Statement coverage of at least 85% in `kernel`, `model`, `services` and `engine`; the threshold is enforced
  in CI.
- The 2026-12-05 decision defers Windows and macOS testing for this cycle, so Windows and macOS results
  cannot block acceptance.
- By default an item has 60 seconds across setup, call and teardown. The suite reports
  suspended asyncio frames at 80% of the item limit (48 seconds by default). The native
  watchdog dumps thread stacks and exits with status 1 at the limit. In Core and PostgreSQL
  CI, only `workflow-limits`, `workflow-runtime`, `workflow-spans`, `workflow-recovery`, `workflow-upgrade`, `workflow-human`,
  `workflow-actions`, `workflow-repeats`, `workflow-effects`, `workflow-ballots`,
  `workflow-interruptions`, `workflow-receipts`, `workflow-reviews` and `knowledge-lifecycle`
  pass `-o faulthandler_timeout=150`. PostgreSQL also uses that setting for
  `workflow-action-publication` (29 entries in total, diagnostics at 120 seconds). The two
  `workflow-reversals` entries use `-o faulthandler_timeout=300` with diagnostics at
  240 seconds (rulings 198.5 and 204.5). Use `-o faulthandler_timeout=240` for the local
  full default suite.
  Full-pipeline process tests run in
  `workflow-interruptions`. The kit process tests keep the 60-second default.
  PostgreSQL jobs pull the selected image before pytest. Locally, pull the image first
  or use `-o faulthandler_timeout=300` for a cold container to allow the fixture's
  240-second Compose startup budget.
  Shorter domain deadlines still apply. A hard exit can leave coverage, JUnit output and finalizers
  incomplete. Keep pytest's built-in fault-handler plugin enabled. Disabling it with
  `-p no:faulthandler` removes the two registered fault-handler options, so `--strict-config`
  rejects the configuration at startup. [Issue 18 measurements and controls](issue-18-policy-schedule-stall.md).
- Before publication, apply the local ceilings to every item the push adds or affects
  (ruling 246.4). In Core and PostgreSQL, allow 30 seconds in `workflow-kit` and in
  every non-workflow part except `knowledge-lifecycle`, 75 seconds in the parts with a
  150-second watchdog, `knowledge-lifecycle` among them (ruling 311.2), and 150 seconds
  in `workflow-reversals`. An item is affected if
  the push changes its module, any helper, fixture, `conftest` or configuration it uses,
  or any product module on its execution path. When in doubt, count it as affected.
  If an unaffected item passes over its ceiling, list its local time and its hosted
  maximum from the nearest completed run on `main` in the execution report. That overrun
  does not block publication.
  Any local failure or watchdog exit blocks publication.
- If an affected item passes over its ceiling, run its part once more with the CI
  command while the same executor has no other test run on the host. Record both times
  and what else was running in the execution report. The lower time is the figure of
  record. If it exceeds the ceiling, correct the item or obtain an Architect ruling
  before publication (ruling 250.5).
- Read and keep the process list before starting artificial load (busy processes or
  other deliberate host-wide load), start only when no other executor has tests running
  on the host, and end the current scenario and stop the load if another executor
  starts testing (ruling 252.4).
  If an item fails or hits a watchdog during another executor's artificial load, treat
  that gate reading as void, keep and report the raw result and evidence of overlap,
  and run the part again after the load ends.
  Another executor's ordinary tests do not count as artificial load, so use the lower
  time for passing overruns and block publication on any failure or watchdog exit
  (ruling 250.5, item 1).
  Pauses injected inside a single test process need no host check.
- Run one of your own gate parts at a time and report any overlap, since running two
  together makes a stop in either inconclusive and neither reading counts as a
  figure of record (ruling 258.3).
- A change to `tests/conftest.py`, a plugin it registers or the pytest configuration
  affects every item. For such changes, time the touched modules, the partition guards
  and every part with an item at 48 seconds or more in the nearest completed hosted run
  on `main`. State in the execution report that this rule was used (ruling 250.5).
- In the execution report, list each item that takes 48 seconds or more in any job
  of any hosted part. Give its time alongside its time in the same job in the nearest
  completed run on `main`. Show medians against that run for context only. At 60 seconds
  or more, split the item or obtain an Architect ruling before merge, regardless of the
  part's watchdog (ruling 246.4). The only standing exception is
  `test_reversal_requires_a_new_ballot` on SQLite and PostgreSQL: keep it as one item below
  80 seconds on a hosted runner and refer 80 seconds or more to the Architect (rulings 246.3,
  280 and 292).
  Its 150-second local ceiling and 300-second watchdog still apply.
- For every work package, the slowest hosted core job must finish within 15 of its 20 minutes,
  and the slowest complete PostgreSQL job within 19 of its 25 minutes. Record the duration of
  every hosted job on the submitted commit.
- The default suite runs a fixed sample of catalogue histories and enforces the 85% coverage floor.
  Dedicated Python 3.15 jobs run the complete `proof` selection on SQLite (Linux) and
  PostgreSQL (Linux) on every pull request and push to `main`. Each proof job must finish within
  15 minutes of its 20-minute limit. These jobs run without coverage. All other jobs have a
  five-minute limit. [Ruling 39](https://github.com/FBAMBOO/eaief-product/issues/17#issuecomment-7369790368).
- A test is never deleted, skipped or loosened to make a build pass. If a test is wrong, fix it and say so in
  the report.

### PostgreSQL partitions

[Foundation CI](../../.github/workflows/ci.yml) runs 31 parts per PostgreSQL cell
(ruling 278 on #98, rulings 249.3, 302.3, 309.4 and 311.2 on #99, rulings 326 and 327 on #141 and ruling 335 on #137).
PostgreSQL 14 and 19 each run on Python 3.11 and 3.15,
giving 124 producer jobs and four evidence jobs. Sixteen parts use the
`workflow-` prefix. The other fifteen divide the default collection as follows.
In both families, `workflow-upgrade` runs the pipeline change cases separately from
`workflow-recovery` (ruling 335). Module names in the table omit `test_` and `.py`.

| Part | Selection |
|---|---|
| `contract-and-selected-acceptance` | Contracts except `workflow_engine`, plus acceptance `context_projection` and `catalogue_identity` |
| `selected-verification-acceptance` | Acceptance `s1_verification`, `generated_verification`, `verification_lifecycle` and `verification_gate_conditions` |
| `pinned-acceptance` | The eight `PINNED_ACCEPTANCE` modules and `retrieval_relevance` |
| `action-acceptance` | Acceptance `s4_actions`, `governed_execution_controls` and `governed_planning` |
| `remaining-acceptance` | The rest of the acceptance directory |
| `action-resilience` | Resilience `action_crash_recovery`, `compensation_claim`, `execution_fences` and `governed_plan_conflict` |
| `suites-and-requirements` | The rest of resilience, including `budget_concurrency`, all of perf, security and unit, and integration `budget_ledger` and `default_requirements` |
| `governed-integration` | The six `GOVERNED_INTEGRATION` modules |
| `pinned` | The ten `PINNED_INTEGRATION` modules plus `enrichment` and `requirement_gates` |
| `knowledge-store` | Integration `knowledge_storage` and `knowledge_ordering` |
| `knowledge-use-a` | Integration `knowledge_context`, `_derived`, `_preservation`, `_reviews`, `_use` and `_verification` |
| `knowledge-use-b` | Integration `knowledge_deletion`, `_learning` and `_tasks` |
| `knowledge-use-c` | Integration `knowledge_feedback`, `_flags`, `_notices` and `_restart` |
| `knowledge-lifecycle` | Acceptance `s6_knowledge` |
| `other-tests` | All default tests outside the other 30 selections |

PostgreSQL splits `tests/integration/test_workflow_actions.py` by function. Each
`path::function` selects all parameters. Core runs the whole module in `workflow-actions`.

| PostgreSQL part | Functions | Cases |
|---|---|---:|
| `workflow-action-publication` | `test_action_at_the_task_boundary` and `test_action_refusal_at_publication` | 26 |
| `workflow-actions` | The seven functions for assessment, planning, erasure and submission listed in `POSTGRES_ACTIONS` | 26 |

[Selection guards](../../tests/contract/test_proof_selection.py) bind names to
paths and compare each PostgreSQL command's collection with its expected nodes.
They check both action lists against the collected module and reject missing or repeated
functions. Assign each new action function to one list and update the counts. Each
default node has one owner per family. The [evidence guards](../../tests/contract/test_postgres_evidence.py)
check each part's XML and coverage paths. The delivery step checks all reports
and producer status. The [PostgreSQL checker](../../tools/check_postgres_run.py)
then reads each of the 31 reports once, and coverage combines one input per
part before applying the three 85% floors.

### Core partitions

Core runs 25 parts on each of Python 3.11 through 3.15 (125 producers and five combining
jobs). The four parts of ruling 326 use these selections. Both families keep the default
60-second watchdog for these modules.

| Core part | Selection |
|---|---|
| `knowledge-use-a` | Integration `knowledge_context`, `_derived`, `_preservation`, `_reviews`, `_use` and `_verification` |
| `knowledge-use-b` | Integration `knowledge_deletion`, `_feedback`, `_flags`, `_learning`, `_notices`, `_restart` and `_tasks` |
| `selected-integration` | Integration `default_requirements`, `enrichment`, `execution_observations`, `execution_recovery`, `mcp_discovery`, `requirement_gates` and `source_deletion_reach` |
| `other-tests` | All default tests outside the other 23 selections. The command uses only `--ignore` paths so new files outside those selections run here. |

### Test environment for partitioned Linux jobs

On pull requests, only the Core and PostgreSQL partitions use a private 2 GiB tmpfs
for pytest (ruling 269 on #103). Each worker checks its actual base before collection.
A missing mount or a base outside it fails setup. The test log identifies both worker
filesystems. Check the usage and cap in the log and step summary on a storage error.
Keep the per-item and session pressure readings. A slow commit on this verified tmpfs
goes to the Architect with its readings, outside the disk re-run rule.

Memory-backed files can hide excess commits, write amplification, writeback errors,
real checkpoint and lock contention, missing or misordered syncs and deadline failures
that occur only at disk speed. Every push to `main` therefore runs the whole suite on
disk and keeps the stall record. Such runs are never re-run. PostgreSQL data stays on
disk throughout. Proof and other jobs keep their existing storage.

Even on pull requests, the four storage-blob modules and the file-link cases listed in
`.github/actions/gate-tree/gate_tree.py` use a separate disk directory. Their JUnit
records name the filesystem. Include new physical storage checks in that selection.
The disk re-run rule still applies to this group. Reopening files after killing a client
on a live mount tests recovery and visibility. It cannot establish power-loss durability.

## 5. Defect procedure

For every functional gap, failed test or remediation item:

1. Record the triggering conditions, the expected behaviour and the observed result in the pull request.
2. Investigate two places separately: the **point of failure** (how the wrong result arises and how that step
   could produce the right result directly) and the **point of containment** (how a wrong result is withheld
   while a supported result is still let through).
3. For each place, look for relevant open-source implementations while continuing local reproduction and
   repair. Record the repository, tagged version, technique and its limits, or the search terms and the reason
   nothing suitable was found. Reuse earlier research for the same failure.
4. Test the change against the original failure and against a valid positive control. Keep the raw result and
   the delivered result separately.
5. State in the report why the change was adopted or discarded.

## 6. Execution report (pull request description)

```
## Summary
## Scope delivered                (deliverable by deliverable, with paths)
## Acceptance criteria            (criterion by criterion: how demonstrated, test names)
## Commands run and results       (exact commands, pass and fail counts, coverage; raw output for failures)
## Not run or not verified        (and why)
## Deviations from the design
## Defects investigated           (per section 5, if any)
## Dependencies added             (name, version, licence)
## Known limitations and follow-ups
```

Report results as they are. A failing or skipped check is stated as such with its output.

## 7. Review report (pull request review)

```
## Verdict                        (approve | changes required)
## Independently reproduced       (commands run by the reviewer and results)
## Acceptance criteria check      (criterion by criterion: confirmed | not confirmed | not checked)
## Findings                       (blocker | major | minor; file:line; what is wrong; why it matters)
## Design conformance             (layering, ports, policy enforcement, idempotency, events)
## Test adequacy                  (missing negative cases, missing positive controls, flaky patterns)
```

The 2026-12-05 decision defers Windows and macOS, so a review proceeds without Windows or macOS results in
this cycle and does not raise Windows-specific or macOS-specific behaviour as a finding.

The Reviewer does not fix code. Findings are specific enough to act on without a conversation.

## 8. Data and privacy

Development uses English synthetic or appropriately licensed public inputs only. Site data, connection
details, credentials and custody materials stay outside the repository. Requests to outside services made
during development contain no owner, account or project identifiers.
