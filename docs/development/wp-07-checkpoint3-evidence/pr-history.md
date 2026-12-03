## Summary

Closes #27. **Checkpoint 3 stopped under ruling 40(e).** PR head `8bac7aa6bb78f6b060aa9ce0c7fa00082e982754`. After `16ea839218b26ddf0ea8d09bac87466e7a24017b`, selected source `04ff18c600b0a34ee5823a41b89a8ac968d6d814` ran once on S1 and the hold-out on SQLite, PG14 and PG19. [Raw results and independent recount](https://github.com/FBAMBOO/eaief-product/tree/3e40cb94c552bf0011e74ba0b0eceebb61c726d2/docs/development/wp-07-q02-verification)

Checkpoint 2 was evaluated at `0984c7768be8a5941dd6b7b800102794fe1f8a8c`. **Checkpoint 2 remains blocked.** The completed first attempt had 12 successful jobs and 14 failures. PostgreSQL 19 / Python 3.11 exceeded its margin by 32 seconds. The Windows 3.11 administrative expiry is preserved on issue #26. Exact vector and fused search, notice maintenance, store-only rebuild and governed reread are implemented. At checkpoint 2 the stored-plan executor awaited an outbox ruling. Ruling 36 subsequently specified zero retrieval outbox rows. [Investigation and raw plans](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/docs/development/wp-07-investigations.md)

<!-- WP07-CP3 -->
The Architect declined checkpoint 2 and issued rulings 33–39. WP-07 will publish no new event types. Ordinary plan execution must persist the plan, results, decision and audit in one transaction with zero outbox rows. The approved digest remediation excludes test-side statistics collection. [Task ruling](https://github.com/FBAMBOO/eaief-product/issues/27#issuecomment-7384235978) · [Ruling 43](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7384235568)

The separate digest commit `7e741fee99b2f52e3961dd678d0d5caa9b2c613e` has 518 focused digest/default/archive checks passing locally. It pins all 30 omitted defaults and identifies the main writer `b9e1158` and checkpoint 1 writer `307c7c6` in the archive. Its complete default Linux run on SQLite and PostgreSQL 19 selected 1,802 items. The 60-second watchdog terminated pytest on the PostgreSQL lexical-with-embedder A5 item during the rebuilt snapshot, inside the native query. Pytest exited 1 without producing a suite conclusion or JUnit file. Other diagnostic connections used the same local database during this run. The captured stack does not establish how long that single SQL statement ran. The remaining items had not finished, so publication of the digest commit was deferred until the full ruling 35 remediation passed.
The ruling 34 and 35 remediation at `8bac7aa6bb78f6b060aa9ce0c7fa00082e982754` completed the default Linux / Python 3.15.2 suite with SQLite and PostgreSQL 19 before publication. **1784 passed, 21 optional cases skipped, 100 dedicated proof cases deselected, 93.34% coverage.** All 322 PostgreSQL cases ran and passed. The full run took 1643.06 s locally. Ruff, formatting, strict typing, build and wheel inventory passed. The previous combined local head completed all A5 cases but failed one architecture assertion because its port imported AnyIO. The native adapter now obtains the runtime cancellation deadline. Its original failing architecture check and the finite, cancelled and restored scope controls pass. The separate digest commit is `7e741fe`.
 
The restricted PostgreSQL 14 and 19 plan archive records eight fresh/analysed native runs. On PG19 an isolated watchdog run had 177 logged statements over 30 ms, 52.560 s cumulatively, 0.471 s at the maximum. The correction brought the representative prepared query from 378.75 to 7.35 ms before statistics, and from 10.26 to 6.17 ms after statistics. PG14 measured 79.63 to 11.01 ms fresh and 20.46 to 8.23 ms analysed. Per-query tests require the posting and segment indexes in both states. A native cancellation produced SQLite error 9 or PostgreSQL 57014, one stored unavailable observation, zero partial hits and a successful subsequent citation. No test runs ANALYZE for the product. The bundled candidate moves the vector job to Python 3.15. [Ruling 35 investigation](https://github.com/FBAMBOO/eaief-product/blob/8bac7aa6bb78f6b060aa9ce0c7fa00082e982754/docs/development/wp-07-investigations.md)
<!-- WP07-Q02 -->
### First complete Q02 observation

Measured the immutable commit `cdcc8cad32638575eb39b51b95d2abc27de65e4f` on Linux / SQLite with sqlite-vec, using the public visitor, the unchanged 348 documents and 122 judgements. The protocol is the published lexical score, an untrained 256-dimensional feature hash, and reciprocal-rank fusion with constant 60. The first result was written once, and its hybrid thresholds were frozen immediately from that result. Raw rankings SHA-256 **b0a028381ff0eb3432bce953d1ada60b2c25917e0037af914278fde8d69f9885** (compressed archive).

| Method | k | Precision (correct / requested) | Recall (correct / 192) | Returned | Shortfall |
|---|---:|---:|---:|---:|---:|
| lexical | 1 | 96/122 (0.7869) | 96/192 (0.5000) | 120 | 2 |
| vector | 1 | 84/122 (0.6885) | 84/192 (0.4375) | 122 | 0 |
| fused | 1 | 89/122 (0.7295) | 89/192 (0.4635) | 122 | 0 |
| lexical | 5 | 96/610 (0.1574) | 96/192 (0.5000) | 600 | 10 |
| vector | 5 | 107/610 (0.1754) | 107/192 (0.5573) | 610 | 0 |
| fused | 5 | 104/610 (0.1705) | 104/192 (0.5417) | 610 | 0 |
| lexical | 10 | 96/1220 (0.0787) | 96/192 (0.5000) | 1200 | 20 |
| vector | 10 | 107/1220 (0.0877) | 107/192 (0.5573) | 1220 | 0 |
| fused | 10 | 107/1220 (0.0877) | 107/192 (0.5573) | 1220 | 0 |

**A2 fails the hybrid-versus-lexical criterion at k = 1.** The measured thresholds and judgements are fixed. No scoring or threshold adjustment followed this observation.

<details><summary>Per-query differences in the number of judged relevant hits returned, hybrid minus lexical</summary>

- More at k=1 · none.
- Fewer at k=1 · birch-delivery-direct (-1), cedar-delivery-direct (-1), elm-delivery-direct (-1), hazel-delivery-direct (-1), maple-inspection-direct (-1), oak-delivery-direct (-1), spruce-delivery-direct (-1).
- More at k=5 · alder-inspection-direct (+1), birch-inspection-direct (+1), cedar-inspection-direct (+1), hazel-inspection-direct (+1), larch-inspection-direct (+1), pine-inspection-direct (+1), spruce-inspection-direct (+1), willow-inspection-direct (+1).
- Fewer at k=5 · none.
- More at k=10 · alder-inspection-direct (+1), birch-inspection-direct (+1), cedar-inspection-direct (+1), hazel-inspection-direct (+1), larch-inspection-direct (+1), maple-inspection-direct (+1), oak-inspection-direct (+1), pine-inspection-direct (+1), rowan-inspection-direct (+1), spruce-inspection-direct (+1), willow-inspection-direct (+1).
- Fewer at k=10 · none.

</details>
<!-- /WP07-Q02 -->
<!-- WP07-CANDIDATE -->
### Checkpoint 3 candidate evidence

SQLite and PostgreSQL 19 ran the identical frozen query protocol on `cdcc8cad32638575eb39b51b95d2abc27de65e4f`. All 366 lexical ranked lists and all 122 hybrid top-one results matched between stores. For each of the seven first-place losses, distinct lexical and vector documents each received 1/61. The stable identifier order selected the irrelevant vector result. PostgreSQL 14 independently reproduced both PostgreSQL failures under pytest.

| Relevant documents delivered | k = 1 | k = 5 | k = 10 |
|---|---:|---:|---:|
| Lexical, both | 96 | 96 | 96 |
| Vector, both | 84 | 107 | 107 |
| Hybrid, SQLite | 89 | 104 | 107 |
| Hybrid, PostgreSQL | 89 | 97 | 107 |

At k=5 the ordered native vector lists differed on 99 of 122 queries. The fused lists differed on 78, seven of which cost one relevant hit each on PostgreSQL. The two libraries' scalar distances on identical float32 coordinates reproduced both vector orders for every one of those seven. For Alder inspection, SQLite placed the relevant card at 1.0426547527313232 before the dispatch card at 1.0426548719406128. PostgreSQL gave both 1.042654783161263 and resolved the tie by identifier. A second calculation using SQL joins over the archived rankings and frozen judgements reproduced all 18 store/method/cutoff observations, including their denominators, returned counts and shortfalls. The PostgreSQL ranked-observation archive has SHA-256 `bf0d91cde1848150df230445665de1396cdd1540cd1e4c27b47e274875c470be`. The search reviewed OpenSearch neural-search 3.0.0.0 source and reciprocal-rank tests, and NIST trec_eval v9.0.8 prefix-count source and expected-output tests. Neither imposes EAIEF's cross-store or lexical-dominance acceptance criteria. [OpenSearch rank tests](https://github.com/opensearch-project/neural-search/blob/fb5cf4253021f3990e49e209da8ad79e16715dbd/src/test/java/org/opensearch/neuralsearch/processor/normalization/RRFNormalizationTechniqueTests.java) · [trec_eval precision](https://github.com/usnistgov/trec_eval/blob/d95ca64e14a47d763ae349fb65e6d8cde4141dbd/m_P.c)

The live acceptance test rejected SQLite at k=1 and PostgreSQL at k=1 and k=5. The other four items passed, including both stores at k=10 and the integrity control that pins the original deficit. The corpus, first thresholds and scoring remain as measured. At k=5 PostgreSQL gained one relevant document against lexical on pine-inspection-direct, with zero losses. At k=1 and k=10 the per-query differences against lexical matched SQLite. The SQLite differences in both directions are listed above.

The ordinary governed executor uses the retrieval decision, writes the plan/results/decision/audit together, and leaves the outbox count unchanged. Both stores passed the 041 unknown and supported-fact cases, the multi-method plan, current-locator source checks, unavailable vs empty, witnessed relation traversal and conflict reread. Interrupted native reads yielded zero partial results, and a failed audit rolled back every table. The damaged-posting test exercised the unchanged tenant RLS and restored the catalogue-visible matches by rebuilding the affected tenant. The WP-06 controls are isolated in `075eeca`. They include 102 identical-history comparisons per store and native scale plans over 5,000 observations. Ten deliberately altered retrieval observations each broke the expected independent assertion once. All six unmodified controls passed before and after, with raw failure descriptions preserved in the candidate.

The candidate includes the operator and plugin guide plus two optional fields, runs with zero new event types, and changes no existing migration, timeout or margin. The first S1 measurement, its frozen thresholds, native comparison and all unpublished implementation commits are retained in the checkpoint evidence bundle, ref `evidence/wp07-q02-first`.
<!-- /WP07-CANDIDATE -->

<!-- /WP07-CP3 -->

## Scope delivered

The deterministic, configured embedder uses local token hashing. The vector search computes exact float32 L2 over the eligible set on SQLite and PostgreSQL. Both stores apply the same catalogue read predicate and current standing before ranking. Reciprocal rank fusion defaults to 60, with stable segment identity ties. The portable Embedder and Reranker kits test plugin outputs. A reranker receives only eligible hits and may only permute them. An absent vector extra or native extension is an explicit unavailable method. [Native adapters](https://github.com/FBAMBOO/eaief-product/tree/0984c7768be8a5941dd6b7b800102794fe1f8a8c/src/eaief/adapters/index) · [Ranking controls](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/contract/test_retrieval_vectors.py)

The notice consumer reads WP-05 ingestion events, advances per-object cursors with the batch, and fences a side-by-side rebuild with the current publication version. The store-only rebuild uses a consistent snapshot of the authoritative objects and heads. The result reader currently requires the original principal and checks current authority, the original decision, plan, source, object and live head before releasing a stored citation. It omits historical rank and aggregate counts from the reread. Checkpoint 2 deferred its plan writer. The local checkpoint 3 candidate implements ruling 36. [Maintenance tests](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/integration/test_retrieval_maintenance.py) · [Stored-result test](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/integration/test_retrieval_plans.py)

### Architect's six checkpoint questions

1. **Posting table.** With forced RLS on the restricted role, each shipped plan selected one posting with `index_postings_pkey` and fetched one segment with `index_segments_pkey`. The GIN-only control returned the same locator in all three versions. PostgreSQL 14.25 scanned the segment relation (8.308 ms versus 6.204 ms with postings). PostgreSQL 19.0 made 100 broad tenant/generation index passes (2,433.961 ms versus 2.974 ms). The native match operator lacks the leakproof declaration under these security barriers. Each distinct lexeme adds one posting and two index entries. On this one-term fixture the observed extra bulk-write cost per segment was 0.264, 0.013 and 0.084 ms on 14, 18 and 19. Posting storage was about 51% of segment storage including its deployed indexes. The integration test checks equality after update, delete, interrupted swap and rebuild and checks both tenants through a shared-word control. The guarantee covers trigger-mediated segment writes. A read-only privilege check on PostgreSQL 19 confirmed the restricted application role has SELECT, INSERT, UPDATE and DELETE on its own posting rows with RLS active. Direct SQL mutation of that derived table lies outside the tested invariant. A database-enforced write prohibition would require a separately authorized trigger privilege design. [Complete plans, buffers and sizes](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/docs/development/wp-07-postgres-plans.json.gz) · [PostgreSQL controls](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/integration/test_retrieval_maintenance.py)
2. **PostgreSQL 18.** The original sequential plan was the GIN candidate. On 18.7 its measured alternative scanned the tenant/generation index 100 times (1,645.719 ms). The shipped posting path took 2.959 ms and read one segment by primary key. On 14, 18 and 19 the 10,000-segment test now requires both indexes and rejects a sequential segment scan for the rare term. These local plan times describe the database statement. The five-second integration bound covers the complete governed query. [Selective query test](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/perf/test_retrieval_lexical.py)
3. **Scores.** The lexical score remains the mean of `f/(1+f)` over distinct query words within one segment. Vector scores use `1/(1+L2)`. Fusion uses reciprocal ranks from each admitted method. No scoring adjustment was made against S1. [Ranking implementation](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/src/eaief/services/retrieval/ranking.py)
4. **S1 freeze.** The 348 documents and 122 judgements compare byte-for-byte with `fac4fab`. Document SHA-256 is `5ab8960178f507e8a9bdebf38a6760c773e8be1437e1a0a0e5a273cccca7aa21`; judgement SHA-256 is `b2f08aaa791fe4c1c2c688a27c7b35d8c721cdb960ccf8c4eec6b9c5cd22cf36`. A5 replays each query string against generated change histories and compares incremental with rebuilt output. Q02 has not been measured. The first complete S1 relevance run will fix the thresholds under ruling 26. [Frozen set](https://github.com/FBAMBOO/eaief-product/tree/fac4fabffa8acf84c98198c7d14834104d28d310/datasets/s1-retrieval)
5. **Ruling 13.** The test records the entire ordered SQL sequence of ordinary governed queries for a withheld-only word and an absent word in each available mode. Separate canonical comparisons include hits, order, scores, reported count and shortfall. Wall-clock distributions, caches, scheduling and hardware side channels remain unmeasured. [Trace and differential tests](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/tests/contract/test_retrieval_vectors.py)
6. **Windows.** Hosted Windows AMD64, Python 3.13.17 and SQLite 3.50.4 loaded sqlite-vec 0.1.6, disabled extension loading and returned 5.0 for the 3–4–5 L2 control. The first diagnostic workflow had a YAML parse error and ran zero jobs. The corrected diagnostic commit passed on its first attempt. Foundation's Linux and Windows SQLite 3.13 cells and PostgreSQL 19/Python 3.11 cell require the native kit. All other core/PostgreSQL cells require absence. The matrix, job limits and proof jobs retain the checkpoint-1 layout. [Initial diagnostic](https://github.com/FBAMBOO/eaief-product/actions/runs/47123727260) · [Successful hosted Windows job](https://github.com/FBAMBOO/eaief-product/actions/runs/47125590442/job/144320960312)

## Acceptance criteria

| Criterion | Evidence |
|---|---|
| A1 | SQLite and PostgreSQL passed the portable index kit with vector present and missing. Candidate controls exercise refusal of an unsupported filter, tenant boundaries and interruption during rebuild. `tests/contract/test_retrieval_vectors.py::test_native_exact_vector_and_fusion_noninterference[asyncio-postgres]`. |
| A2 | **S1 missed the frozen threshold at k=5.** All three stores delivered S1 hybrid 96/98/107 vs lexical 96/96/96, with thresholds 89/104/107. Hold-out hybrid 96/96/96 vs lexical 96/96/96. Hold-out met the lexical comparator. `tests/acceptance/test_retrieval_relevance.py::test_shipped_methods_meet_frozen_thresholds[postgres-5]`. |
| A3 | Native lexical/vector/fused paired comparisons include hits, scores, order, counts and shortfall. The candidate handles forged hidden/withdrawn/foreign postings, a missing readable posting, unaffected siblings and tenant-local rebuild. `tests/integration/test_retrieval_maintenance.py::test_rebuild_restores_corrupted_synthetic_posting_snapshot[asyncio]`. |
| A4 | Two interleaved histories exercise standing before and after catch-up. History mode preserves withdrawals and current access. `tests/contract/test_retrieval_index.py::test_history_marks_standing_but_never_restores_a_withdrawal[asyncio-sqlite]`. |
| A5 | Each native store compares 488 frozen-query and 40 generated-query pairs before and after rebuild. Notice/rebuild interruption retains the published generation. The ruling 35 native plan checks run fresh and with product-managed statistics on PostgreSQL 14 and 19. `tests/integration/test_retrieval_maintenance.py::test_store_only_rebuild_replays_generated_changes_and_every_s1_query[asyncio-postgres-fused]` and `tests/integration/test_retrieval_maintenance.py::test_notice_boundaries_commit_positions_and_projection_together[asyncio-sqlite]`. |
| A6 | Candidate tests on both stores cover ordinary atomic execution and rollback, live captured versus quarantined data, ACL re-verification, independent source outcomes, bounded partial/empty/unavailable and the federated plan. `tests/acceptance/test_retrieval_findings.py::test_one_plan_carries_live_fusion_catalogue_and_authoritative_relation_outcomes[asyncio-postgres]` and `tests/integration/test_retrieval_plans.py::test_plan_receipt_rolls_back_all_tables_when_audit_publication_fails[asyncio-sqlite]`. |
| A7 | The retrieval layer preserves the 041 unknown reason, the separately supported fact and its witness, witnessed relations and open conflict witnesses. `tests/acceptance/test_retrieval_findings.py::test_041_retrieval_preserves_unknown_and_labels_document_authority[asyncio-sqlite]` and `tests/acceptance/test_retrieval_findings.py::test_041_retrieval_delivers_the_supported_fact_and_existing_witness[asyncio-postgres]`. |
| A8 | 348 English synthetic documents and 122 independently generated judged queries remain byte-identical to `fac4fab`. Their digests are checked before measurement and against the first-result archive. `tests/acceptance/test_retrieval_dataset.py::test_committed_judgements_match_seed_and_editorial_assignments`. |
| C1 | Remediation passed 26/26. PostgreSQL 14/Python 3.15 exceeded 1,140 s by 83 s. Checkpoint 3 has no hosted timings. `tests/perf/test_retrieval_lexical.py::test_selective_query_uses_native_indexes_over_ten_thousand_segments[asyncio-postgres]`. |
| C2 | The 30 digest defaults are pinned, changed defaults are detected and main-written archive controls survive. The two additional optional structured fields preserve archived digests. The original compatibility checker accepted all three baselines. `tests/contract/test_retrieval_defaults.py::test_thirty_published_defaults_and_one_breaking_default_change`. |
| C3 | Checked valid, unavailable and refused native searches plus cancellation and replay controls. `tests/contract/test_retrieval_index.py::test_refusals_and_interrupted_rebuild_keep_the_positive_control[asyncio-sqlite]`. |
| C4 | Embedder identity, dimension and reciprocal-rank constant come from configuration. `tests/contract/test_retrieval_vectors.py::test_out_of_tree_embedder_and_reranker_controls[asyncio]`. |
| C5 | The saved report is checked against actual collected test IDs. `tests/contract/test_execution_report.py::test_execution_report_rejects_missing_sections_and_uncollected_ids`. |
| C6 | The candidate guide covers optional installation, portable kits, native vector and postings limits, planner ownership, stored and live reads, bounded methods and the Q02 result. `tests/contract/test_retrieval_vectors.py::test_hidden_only_and_absent_paths_execute_identical_statements[asyncio-postgres]`. |

## Commands run and results

<!-- WP07-CANDIDATE-CHECKS -->
**Local candidate.** Ruff passed, all 319 Python files were formatted, strict mypy passed on 162 sources, and the wheel contained 173 entries. All 293 owned Python files passed the encoding check. The frozen export (1,554 files) and 15 v2 contracts matched. Schema comparisons with `b9e1158`, `307c7c6` and `0984c77` returned compatible. In addition to the 3 failing/4 passing Q02 items on SQLite and PG19, separate local selections passed 20 source/structured controls, 4 native deadline controls, 4 WP-06 replay/scale controls, both conflict rereads and 530 digest/catalogue/retrieval contract tests. The ten-mutation run on `beec40f` detected every deliberately altered observation. A clean offline Python 3.11 wheel installation exported contracts, upgraded SQLite to 0005 and checked the migration, passed both external plugin controls, refused a dropped hit and measured native L2 = 5.0. The separate clean Python 3.15 offline wheel installation lacked cached dependencies. The built 3.15 wheel inventory and source tests ran successfully. Full local runs on SQLite and PostgreSQL 19. `7b02f32` last recorded 37% of 1,838 selected, with no pytest summary or final JUnit file. `16ea839` last recorded 12% of 1,847 selected, with no pytest summary or final JUnit file.
<!-- /WP07-CANDIDATE-CHECKS -->

<!-- WP07-CP2-LOCAL -->
**Checkpoint 2 historical results**

- On head `0984c7768be8a5941dd6b7b800102794fe1f8a8c`, Ruff, formatting (306 files), strict mypy (156 source files), build, wheel inspection, wheel smoke, dataset regeneration, explicit-encoding audit (280 files), frozen-export comparison and unchanged contract compatibility checks passed. Python 3.11 outside the checkout exercised the installed wheel's two plugin kits. The complete absent-extra subset passed 18/18 on SQLite and PostgreSQL 14. Both extra-installed/missing-native-extension controls passed.
- The method-specific A5 campaign without coverage passed on SQLite and PostgreSQL 19: 976 frozen-query and 80 generated-query pairs in all. The longest uncovered item took 38.129 seconds. The final combined default `uv run pytest` selected 1,795 items and stopped in the unchanged 60-second watchdog during PostgreSQL 19 lexical A5 without an embedder. Its stack was waiting for the native query in the incremental snapshot loop. There is no final local pass count or coverage percentage. The complete suite is **not green**.
- Hosted attempt 1 recorded 39 revision-digest failures in each of the 14 failed jobs at completion. Three were independent serialized-field-set assertions, and 36 were single-field sensitivity cases for AdapterManifest, RetrievalPlan and RetrievalResult. The generated complete-shape fixtures did not populate the newly default-omitted fields. The hosted Windows 3.11 job also expired during an ordinary policy installation. I recorded and verified the original 313,689-byte log on issue #26. This head carries no administrative phase instrumentation. [Digest failures on Linux](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538323) · [Hosted recurrence and original log](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7382829074)
- The ordinary plan-writer prototype also refused before publishing on both stores. Ordinary query decisions do not create the admin-only identity binding that its tentative writer guard expected. The current head covers the original executor’s governed reread. Ordinary-authority fencing, domain-table invariance, transactional publication, cross-principal semantics, audit-only exclusion reasons and bounded source verification remain open.

**Checkpoint 2 diagnostic proposals, superseded by rulings 34–36**

- In a separate, unpublished test patch I populated the three revision examples, kept the per-field digest rejection checks, and added three records exported by checkpoint 1. All 514 digest tests passed. A further 193 model and schema tests passed. The historical records also passed the explicit UTF-8 read alongside all four encoding controls. Both hosted Python 3.13 core jobs passed the SQLite native vector controls before their digest failures. [Linux 3.13](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538323) · [Windows 3.13](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538652)
- In that same patch, PostgreSQL collects planner statistics immediately after each test-fixture bulk load. The covered maintenance suite passed 11/11 with the original 60-second per-item watchdog. The four PostgreSQL A5 items took 9.959, 9.080, 9.423 and 14.090 seconds. Across both native stores they compared 976 frozen-query and 80 generated-query before/after pairs. This run alone cannot attribute the original stall to stale statistics. The patch changes test files and the investigation note. It applies cleanly to the published head, and its SHA-256 is `1bc664df2c34ebc1de583f11046a1281daafec933bd833b2b25824834087e897`. It has no hosted result.
- Full local verification of the unpublished correction used Linux, Python 3.15.2, SQLite and PostgreSQL 19 with both vector extensions. `uv sync --locked --extra dev --extra postgres --extra vector` and `uv run --no-sync pytest` with JUnit output ran the default selection and watchdog. **1,777 passed, 21 skipped, 100 dedicated proof cases deselected, zero failures, 93.43% coverage** in 27m 59s. `tools/check_postgres_run.py` confirmed all 321 marked PostgreSQL cases passed. The model reached 99.40% and all nine checked coverage groups cleared 85%. Ruff, format, strict mypy, the explicit-encoding audit and wheel/sdist build also passed. During this run the historical fixture reader was changed to name UTF-8 explicitly. Pytest had already collected that module. All three affected historical cases and the four encoding controls passed on the final patch. GitHub has only tested the published head above.
- For the event ruling, I validated one synthetic instance of every published event type with both the current and proposed Draft 2020-12 schemas and both runtime decoders. All 144 existing event types passed both. Each proposed retrieval notice passed the proposed schema and decoder and was rejected by both existing consumers. Keeping the public event version therefore requires an explicit reader-rollout or event-delivery decision as well as the compatibility-checker decision.
<!-- /WP07-CP2-LOCAL -->

<!-- WP07-REMEDIATION-CI -->
Foundation attempt 1 finished at 17:57:12 UTC on 3 December 2026 at `8bac7aa6bb78f6b060aa9ce0c7fa00082e982754`. All 26 jobs passed. All four complete PostgreSQL jobs ran 322 PostgreSQL tests with zero skips. The 26 original logs showed no unexpected administrative expiry. [Run 47164369360](https://github.com/FBAMBOO/eaief-product/actions/runs/47164369360/attempts/1)

| Group | Longest cell | Elapsed | Limit | Against limit |
|---|---|---:|---:|---:|
| Core | Windows / Python 3.14 | 13m 36s | 15m | 1m 24s under |
| Complete PostgreSQL | PG14 / Python 3.15 | 20m 23s | 19m | 1m 23s over |
| Proof | Windows SQLite / Python 3.15 | 3m 45s | 15m | 11m 15s under |

<details><summary>All 26 completed jobs</summary>

| Job | Conclusion | Min:sec |
|---|---|---:|
|Build and frozen export|success|0:24|
|Dependency review and licence inventory|success|0:09|
|Lint and format|success|0:14|
|Native Cedar policy conformance|success|0:18|
|PDF and Office parser conformance|success|0:22|
|PostgreSQL 14 (Python 3.11)|success|16:21|
|PostgreSQL 14 (Python 3.15)|success|20:23|
|PostgreSQL 19 (Python 3.11)|success|13:07|
|PostgreSQL 19 (Python 3.15)|success|12:01|
|PostgreSQL 19 proof (Python 3.15)|success|3:18|
|Real OPA policy conformance|success|0:13|
|SQLite proof (ubuntu-latest, Python 3.15)|success|3:23|
|SQLite proof (windows-latest, Python 3.15)|success|3:45|
|Strict types|success|0:32|
|Tests (ubuntu-latest, 3.11)|success|6:13|
|Tests (ubuntu-latest, 3.12)|success|7:34|
|Tests (ubuntu-latest, 3.13)|success|5:13|
|Tests (ubuntu-latest, 3.14)|success|9:53|
|Tests (ubuntu-latest, 3.15)|success|10:12|
|Tests (windows-latest, 3.11)|success|13:30|
|Tests (windows-latest, 3.12)|success|13:07|
|Tests (windows-latest, 3.13)|success|6:51|
|Tests (windows-latest, 3.14)|success|13:36|
|Tests (windows-latest, 3.15)|success|7:13|
|Wheel smoke (ubuntu-latest)|success|0:34|
|Wheel smoke (windows-latest)|success|0:49|

</details>

<details><summary>Pre-transfer PostgreSQL 19 / Python 3.11 · 25 slowest tests</summary>

Whole-item seconds include setup, call and teardown. [Original job, 13m 07s](https://github.com/FBAMBOO/eaief-product/actions/runs/47164369360/job/144460253643)

```text
12.669s  tests.acceptance.test_catalogue_findings::test_041_requested_pair_has_no_applicable_final_finding[asyncio-postgres]
7.480s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-0]
7.451s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-6]
7.205s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite--6]
7.075s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres--6]
6.886s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-0]
6.834s  tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-6]
6.206s  tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-sqlite]
6.146s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-local-model]
6.107s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-local-model]
5.632s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-without-model]
5.632s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-local-model]
5.605s  tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-postgres]
5.570s  tests.contract.test_domain_contracts::test_contract_cli_exports_independently_and_compares_files
5.520s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-local-model]
5.487s  tests.integration.test_offline_recovery_cli::test_postgres_operator_cli_reports_both_revisions[asyncio]
5.449s  tests.integration.test_offline_recovery_cli::test_operator_cli_restores_administration_and_replays_only_identifier[asyncio]
5.382s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-without-model]
5.364s  tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-0]
5.218s  tests.perf.test_retrieval_lexical::test_selective_query_uses_native_indexes_over_ten_thousand_segments[asyncio-postgres]
5.168s  tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-5]
5.161s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-without-model]
5.160s  tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-2]
5.137s  tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-without-model]
5.125s  tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-7]
```

</details>
<!-- /WP07-REMEDIATION-CI -->

<!-- WP07-CP2-CI -->
**Checkpoint 2** at `0984c7768be8a5941dd6b7b800102794fe1f8a8c`. Attempt 1 completed **12 successful, 14 failed**. All 14 failed jobs recorded the same 39 digest assertions. Windows 3.11 also recorded the previously reported administrative expiry. PostgreSQL 19 / Python 3.11 took 1,172 seconds, 32 seconds over its 1,140-second margin. No hosted item watchdog fired and no job was rerun. [Foundation run 47133008467](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/attempts/1) · [Windows occurrence](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7382829074)

| Group | Maximum | Limit |
|---|---:|---:|
| Core | 13m 23s | 15m 00s |
| Complete PostgreSQL | 19m 32s | 19m 00s |
| Proof | 4m 14s | 15m 00s |

<details><summary>Checkpoint 2 · all 26 final job conclusions and durations</summary>

| Job | Final conclusion | Duration |
|---|---|---:|
| [Build and frozen export](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538066) | success | 0m 27s |
| [Dependency review and licence inventory](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347537969) | success | 0m 16s |
| [Lint and format](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538078) | success | 0m 33s |
| [Native Cedar policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347537880) | success | 0m 12s |
| [PDF and Office parser conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538092) | success | 0m 19s |
| [PostgreSQL 14 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538154) | failure | 14m 11s |
| [PostgreSQL 14 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538368) | failure | 11m 54s |
| [PostgreSQL 19 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538345) | failure | 19m 32s |
| [PostgreSQL 19 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538860) | failure | 12m 50s |
| [PostgreSQL 19 proof (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347537413) | success | 3m 03s |
| [Real OPA policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538328) | success | 0m 14s |
| [SQLite proof (ubuntu-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538342) | success | 1m 57s |
| [SQLite proof (windows-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538258) | success | 4m 14s |
| [Strict types](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538429) | success | 0m 26s |
| [Tests (ubuntu-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538298) | failure | 8m 07s |
| [Tests (ubuntu-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538121) | failure | 10m 17s |
| [Tests (ubuntu-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538323) | failure | 10m 20s |
| [Tests (ubuntu-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538437) | failure | 7m 20s |
| [Tests (ubuntu-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538832) | failure | 8m 06s |
| [Tests (windows-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538530) | failure | 9m 11s |
| [Tests (windows-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538379) | failure | 7m 27s |
| [Tests (windows-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538652) | failure | 13m 23s |
| [Tests (windows-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538410) | failure | 11m 11s |
| [Tests (windows-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347538176) | failure | 9m 30s |
| [Wheel smoke (ubuntu-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347886720) | success | 0m 32s |
| [Wheel smoke (windows-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47133008467/job/144347886916) | success | 0m 53s |

</details>
<!-- /WP07-CP2-CI -->

**Checkpoint 1** at `307c7c6da1dd8ff7718db2d8cd72eac4342c71ef` completed attempt 1 with 26 of 26 jobs successful. Core peaked at 13m 30s, complete PostgreSQL at 16m 22s and proof at 4m 46s. [Foundation run](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/attempts/1)

<details><summary>Checkpoint 1 · 26 jobs on attempt 1, with original durations</summary>

| Job | State | Completed duration |
|---|---|---:|
| [Strict types](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149358) | success | 0m 32s |
| [Real OPA policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149799) | success | 0m 15s |
| [PostgreSQL 14 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149836) | success | 14m 17s |
| [PostgreSQL 19 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149883) | success | 12m 28s |
| [SQLite proof (ubuntu-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149903) | success | 2m 11s |
| [Native Cedar policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149905) | success | 0m 14s |
| [Lint and format](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149945) | success | 0m 16s |
| [Build and frozen export](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149987) | success | 0m 13s |
| [PDF and Office parser conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268149998) | success | 0m 21s |
| [Dependency review and licence inventory](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150003) | success | 0m 09s |
| [Tests (windows-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150011) | success | 7m 00s |
| [PostgreSQL 14 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150032) | success | 16m 22s |
| [PostgreSQL 19 proof (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150084) | success | 3m 24s |
| [PostgreSQL 19 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150093) | success | 13m 15s |
| [SQLite proof (windows-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150195) | success | 4m 46s |
| [Tests (ubuntu-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150213) | success | 5m 28s |
| [Tests (windows-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150242) | success | 9m 37s |
| [Tests (windows-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150315) | success | 12m 53s |
| [Tests (ubuntu-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150346) | success | 7m 05s |
| [Tests (ubuntu-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150462) | success | 5m 23s |
| [Tests (windows-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150479) | success | 13m 30s |
| [Tests (ubuntu-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150543) | success | 7m 21s |
| [Tests (windows-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150552) | success | 13m 07s |
| [Tests (ubuntu-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268150991) | success | 9m 48s |
| [Wheel smoke (ubuntu-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268308044) | success | 0m 24s |
| [Wheel smoke (windows-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/job/144268308065) | success | 0m 44s |

</details>

## Not run or not verified

Checkpoint 3 has no complete default local run or hosted attempt. Its margins, PostgreSQL vector-cell transfer, optional statistics capability, concurrent writer ceiling, guide amendment and independent review are open. The original 1,172-second job emitted no top 25. Wall-clock non-interference was unmeasured.

## Deviations from the design

The tie rule and vector arithmetic were revised after the first S1 result was seen. The development set alone selected lexical-first. The lexical order, embedder and thresholds stayed fixed.

| Contract | Every defaulted addition since main |
|---|---|
| AdapterManifest | dimension |
| SearchQuery | as_of, history, method, embedder, dimension, sources |
| IndexEntry | locator, embedder, dimension |
| IndexHit | locator, standing, source, method, method_scores |
| RetrievalPlan | as_of, history, limit, per_source_limit, expansion_depth, verification_limit, deadline_seconds, catalogue_query (candidate) |
| RetrievalResult | object_ref, locator, method, method_scores, standing, notice_position, returned, shortfall, method_details (candidate) |

The original 30 and two candidate additions preserve historical default wire shapes. On the candidate, the unchanged checker also returned compatible against checkpoint 2 at `0984c77`. The unchanged checker returned `compatible` against main `b9e1158` and checkpoint 1 `307c7c6`. The separate candidate adding two outbox types returned `breaking`. Migrations 0001–0005, the frozen S1 files, application deadlines, CI timeouts and proof job definitions are byte-identical to checkpoint 1. While PR #28 was open, this branch carried its isolated encoding remediation from `33ae3d3` in a separate commit. [Encoding commit](https://github.com/FBAMBOO/eaief-product/commit/f365a1c925afa746ed27d5b97388d5d16be767e3)

## Defects investigated

The investigation keeps raw observations and delivered behavior for the GIN plan, float32 tie oracle, Python 3.11 import, Windows workflow syntax, A5 item watchdog and proposed event-union expansion. A separate Linux/PostgreSQL 19 probe expired in ordinary tenant bootstrap before it reached the retrieval query. Its phase and cause are unknown. The original output was preserved and that probe was not rerun. [Investigation](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/docs/development/wp-07-investigations.md) · [Local bootstrap evidence](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7382181203)

## Dependencies added

The optional `vector` extra pins sqlite-vec 0.1.6 (MIT or Apache-2.0). The designated PostgreSQL 19 cell provisions pgvector 0.8.7 (PostgreSQL License). The dependency review regenerated the 53-entry inventory. [Licence inventory](https://github.com/FBAMBOO/eaief-product/blob/0984c7768be8a5941dd6b7b800102794fe1f8a8c/docs/development/third-party.md)

## Known limitations and follow-ups

Ruling 40(e) requires a further Architect decision. The evidence above includes every development candidate, blind per-query differences, and both PG14 top-25 tables. [Selection before verification](https://github.com/FBAMBOO/eaief-product/pull/29#issuecomment-7388198011)

Main `7de08b3` merged locally at `cad0891`. The import conflict retained both sets of imports. Three PG14 bootstrap deadlines had no phase or commit outcome. All three controls passed in a separate database. [Original log](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7388292442)

<details><summary>Checkpoint 1 report and investigation history</summary>

#### Summary

Closes #27. **Draft, checkpoint 1.** Branch `wp/07-retrieval-indexing` starts at the WP-06 squash `b9e115859f0d50360cd986eacdd9edccc8ecf86d`. Head `307c7c6da1dd8ff7718db2d8cd72eac4342c71ef` delivers the independent S1 judgements and the first lexical Index conformance evidence. The work package remains open for implementation and independent review.

#### Scope delivered

#### Design under rulings 9, 10, 11 and 16

An indexed unit is one captured segment addressed by the tenant, information-object revision and segment locator. Maintenance verifies the locator and text against the stored source document. A query authorizes `retrieval.query` and joins its native matches to the WP-05 source head and both the indexed and current object revisions in a single tenant read transaction. The rule used by the catalogue in `witnesses.py` now renders against either a domain object or SQL columns. The database supplies the caller's enabled roles, clearance and the objects' current ACLs. A withdrawn head suppresses even a historically readable revision. A half-open validity check uses the explicit `as_of`. The first read after a changed head sees its new standing even while the projection is stale. [Object-read predicate](https://github.com/FBAMBOO/eaief-product/blob/wp/07-retrieval-indexing/src/eaief/model/object_access.py) · [Query implementation](https://github.com/FBAMBOO/eaief-product/blob/wp/07-retrieval-indexing/src/eaief/adapters/index/lexical.py)

SQLite FTS5 matches literal normalized word keys and joins its permanent segment rowid. PostgreSQL constructs a native `tsvector`. An RLS-protected posting list indexed by tenant and term narrows its candidates, followed by the native `@@` recheck. Both engines filter before ranking or limiting. Each eligible segment scores the mean of `f/(1+f)` over distinct query words using its own term frequencies. Ties use object ID, revision and segment locator. The port returns the permitted tuple, so the count and shortfall depend only on that tuple and the requested k. No corpus-wide statistic contributes to rank.

The planned vector path computes exact scalar distances over the same eligible candidates using sqlite-vec or pgvector. The query checks embedder identity, dimension and finite values. When a plan requires source ACL re-verification, the eligible set must also pass that bounded verification before scoring. Fusion operates on those method lists with reciprocal rank and a configured constant. The reranker can only permute the permitted list. A requested method without its extension produces an explicit `unavailable` method outcome. A text match carries its revision and locator. Only catalogue and relation methods carry pre-existing evidence.

#### Migration and additive contracts

Migration `0005` creates `index_segments` and `index_positions`. SQLite uses external-content FTS5 with insert, update and delete triggers. PostgreSQL adds `index_postings`, maintained by an invoker-rights trigger. Every PostgreSQL table has forced tenant RLS. The all-tables test seeds each one under two tenants and verifies the restricted role. The SQLite test finds an actual foreign posting on the owner connection, then checks the requesting and owning tenants through the public port. Private rebuild generations publish with a conditional tenant pointer swap. The old generation remains queryable while input is staged, and a concurrent committed edit wins. Optional embedding data, identity, dimension and a notice-sequence column are reserved. Stored plans and results will use the existing revision repository and outbox in their writing transaction. Migrations 0001–0004 retain their original bytes.

The current defaulted wire additions are `SearchQuery.as_of`, `SearchQuery.history`, `IndexEntry.locator`, `IndexHit.locator` and `IndexHit.standing`. Older bytes remain valid. Lexical execution requires an explicit instant. The remaining additive design calls for the embedder identity and dimension on entries and queries, method/source limits and history on plans, and source revision, locator, method score, outcome detail, count, shortfall and consumed notice position on results. Built-in queries derive standing, classification, ACL and validity from authoritative records. A plugin's projection metadata will remain advisory. Provider model calls belong to WP-08.

#### Vector availability and planned CI coverage under ruling 22

| Existing CI cells | Published extension and evidence | Planned vector selection |
|---|---|---|
| Linux SQLite, Python 3.11–3.15 | sqlite-vec 0.1.6 ships an x86-64 Linux wheel. The released binary loaded on all five local Python minors and returned L2 distance 5 for `[0,0]` and `[3,4]`. | Require vector on Python 3.13. Exercise absence on 3.11, 3.12, 3.14 and 3.15. |
| Windows SQLite, Python 3.11–3.15 | The published `win_amd64` wheel contains `sqlite_vec/vec0.dll`, verified as PE x86-64. The CPython 3.13 Windows build enables SQLite extension loading and FTS5. Actual loading on a Windows runner remains open. | Require vector on Python 3.13. Exercise absence on 3.11, 3.12, 3.14 and 3.15. |
| Linux PostgreSQL 14, Python 3.11 and 3.15 | The published `0.8.7-pg14-bookworm` amd64 image supplied PostgreSQL 14.25. A local database from those binaries loaded pgvector 0.8.7 and returned L2 distance 5. | Both cells exercise absence. |
| Linux PostgreSQL 19, Python 3.11 and 3.15 | The published `0.8.7-pg19-trixie` amd64 image supplied PostgreSQL 19.0. A local database from those binaries loaded pgvector 0.8.7 and returned L2 distance 5. | Require vector on Python 3.11. Exercise absence on 3.15. |
| Linux and Windows SQLite proof, Linux PostgreSQL 19 proof, Python 3.15 | Proof uses the same backend capabilities. | Keep the existing proof selection without the extra. |

The three designated vector-enabled cells will fail if the extension fails to load or the positive vector controls do not execute. The product vector extra and that CI wiring come in a later checkpoint. The SQLite probe used the MIT licence from sqlite-vec's dual-licence distribution. pgvector uses the permissive PostgreSQL License. The Windows wheel SHA-256 is `c65bcfd90fa2f41f9000052bcb8bb75d38240b2dae49225389eca6c3136d3f0c`. The Linux x86-64 wheel SHA-256 is `823b0493add80d7fe82ab0fe25df7c0703f4752941aee1c7b2b02cec9656cb24`. [SQLite wheels](https://pypi.org/project/sqlite-vec/0.1.6/#files) · [SQLite licence](https://github.com/asg017/sqlite-vec/blob/v0.1.6/LICENSE-MIT) · [Windows extension configuration](https://github.com/python/cpython/blob/v3.13.10/PCbuild/_sqlite3.vcxproj) · [PostgreSQL 14 image](https://hub.docker.com/v2/repositories/pgvector/pgvector/tags/0.8.7-pg14-bookworm) · [PostgreSQL 19 image](https://hub.docker.com/v2/repositories/pgvector/pgvector/tags/0.8.7-pg19-trixie) · [pgvector licence](https://github.com/pgvector/pgvector/blob/v0.8.7/LICENSE)

#### S1 freeze

The generator labels a station's manual and field card from their editorial assignments. The original 120 judgements and 348 documents are in `9183714`. During vocabulary inspection, station names also matched current documents. `fac4fabffa8acf84c98198c7d14834104d28d310` adds two keyword controls to distinguish words confined to withdrawn notices from words absent from the whole corpus. The final 122 judgements have 96 supported and 26 empty answers. Both dataset commits precede the adapter implementation. S1 has never been run through a ranker in this work. The first complete Q02 measurement still establishes the thresholds under ruling 26.

| Reference seed 41 | SHA-256 |
|---|---|
| S1 documents | `5ab8960178f507e8a9bdebf38a6760c773e8be1437e1a0a0e5a273cccca7aa21` |
| S1 judgements | `b2f08aaa791fe4c1c2c688a27c7b35d8c721cdb960ccf8c4eec6b9c5cd22cf36` |
| S1 manifest | `65b053692d3e291a79c3ef06143b04e7c38a5c6b3ae39aea06b6067cf3e00884` |
| S2 manifest | `a6db71254038244fee2359cb0776c4446c19a5e9b7224dd22d538954bb2a3787` |

S1 gained two files and a new manifest version. All ten existing S1 data files and all six S2 data files compare byte-for-byte with `b9e1158`. The original case 041 inputs and answers remain available.

#### Acceptance criteria

These rows report checkpoint coverage. Rows marked open identify remaining WP-07 acceptance work.

| Criterion | Checkpoint evidence and state |
|---|---|
| Checkpoint 1 A1 | Lexical kit, same twelve paired queries per store, plus native path at 10,000 segments. Vector kit remains open. `tests/contract/test_retrieval_index.py::test_lexical_noninterference_with_same_stored_inputs[asyncio-sqlite]` and `tests/contract/test_retrieval_index.py::test_lexical_noninterference_with_same_stored_inputs[asyncio-postgres]`. |
| Checkpoint 1 A2 | Open. Frozen independent judgements are ready. Lexical, vector and hybrid S1 measurements, per-query differences and thresholds are outstanding. `tests/acceptance/test_retrieval_dataset.py::test_committed_judgements_match_seed_and_editorial_assignments` checks the prerequisite. |
| Checkpoint 1 A3 | Current head/ACL governs stale and caught-up lexical projections. The SQL predicate agrees with the catalogue and literal expectations for 20 generated audiences per store. Vector, fusion and the full change schedule remain open. `tests/contract/test_retrieval_index.py::test_paused_projection_checks_live_head_and_preserves_visible_sibling[asyncio-postgres]` and `tests/contract/test_retrieval_index.py::test_native_read_predicate_agrees_with_catalogue_for_generated_audiences[asyncio-sqlite]`. |
| Checkpoint 1 A4 | Explicit instants, current/history controls and labelled standing pass for lexical search. Full plan and maintenance schedules remain open. `tests/contract/test_retrieval_index.py::test_history_marks_standing_but_never_restores_a_withdrawal[asyncio-postgres]`. |
| Checkpoint 1 A5 | Port-level interrupted rebuild, old-generation read and competing edit pass. Store-only input, incremental replay and generated history equivalence remain open. `tests/contract/test_retrieval_index.py::test_readers_keep_old_generation_and_concurrent_edit_wins[asyncio-postgres]`. |
| Checkpoint 1 A6 | Open. The source connector contract is a prerequisite. Federated plan execution, provenance, audit and explicit method outcomes remain outstanding. `tests/contract/test_source_connectors.py::test_installed_plugins_cover_the_declared_sources[asyncio]`. |
| Checkpoint 1 A7 | Open. The two WP-06 catalogue controls pass. Retrieval-layer propagation and relation expansion are outstanding. `tests/acceptance/test_catalogue_findings.py::test_041_requested_pair_has_no_applicable_final_finding[asyncio-sqlite]` and `tests/acceptance/test_catalogue_findings.py::test_041_positive_control_delivers_the_specific_supported_value_and_provenance[asyncio-sqlite]`. |
| Checkpoint 1 A8 | Generated documents and judgements reproduce their committed bytes at seed 41. The generator and independent checks use no product imports. `tests/acceptance/test_retrieval_dataset.py::test_committed_judgements_match_seed_and_editorial_assignments`. |
| Checkpoint 1 C1 | Local results below. Attempt 1 passed all 26 jobs inside the ruling 39 margins. `tests/perf/test_retrieval_lexical.py::test_selective_query_uses_native_indexes_over_ten_thousand_segments[asyncio-postgres]`. |
| Checkpoint 1 C2 | Product-layer checks and schema compatibility pass. `tests/contract/test_layers.py::test_product_imports_follow_architecture` and `tests/contract/test_domain_contracts.py::test_generated_contracts_match_checkout_and_changed_model_drifts`. |
| Checkpoint 1 C3 | Unsupported queries, wrong or invented locators, foreign revisions and interrupted rebuilds have successful controls. `tests/contract/test_retrieval_index.py::test_refusals_and_interrupted_rebuild_keep_the_positive_control[asyncio-sqlite]`. |
| Checkpoint 1 C4 | Native store and caller state determine ranking. Synthetic identities and fixtures live in tests. `tests/contract/test_retrieval_index.py::test_native_read_predicate_agrees_with_catalogue_for_generated_audiences[asyncio-postgres]`. |
| Checkpoint 1 C5 | Section 6 report with remaining work and unexecuted checks. `tests/contract/test_execution_report.py::test_execution_report_rejects_missing_sections_and_uncollected_ids`. |
| Checkpoint 1 C6 | Developer and user guides cover this checkpoint. The port contract supports an out-of-tree test author. `tests/contract/test_retrieval_index.py::test_lexical_noninterference_with_same_stored_inputs[asyncio-sqlite]`. |

#### Commands run and results

- `uv sync --locked --extra dev` and `uv sync --locked --extra dev --extra postgres` succeeded.
- `uv run ruff check`, `uv run ruff format --check` and `uv run mypy --strict src/eaief` passed. `uv run python -m build --no-isolation`, wheel verification, frozen-export validation and the compatibility comparison of the generated v3 bundle against `b9e1158` passed. The compatibility checker printed `compatible`. An isolated installation from the wheel and the locked core dependencies upgraded a fresh SQLite database to `0005 (head)`, verified its schema, and imported the public Index kit with no test or PostgreSQL packages installed.
- `uv run pytest` on Linux, Python 3.15.2, with SQLite and PostgreSQL 19.0 produced **1736 passed, 21 skipped, 100 deselected in 1552.24s (0:25:52)** and **93.63% coverage**. The PostgreSQL execution gate confirmed 312 PostgreSQL items, zero skipped. Every individual package coverage gate passed. Skips in this environment covered Install the cedar extra for native conformance (1), Set EAIEF_TEST_OPA or install opa for real-server conformance (1), Install the cedar extra for native diagnostic evidence (1), Install the docs extra for the pdf parser (4), Install the docs extra for the docx parser (6), Install the docs extra for the pptx parser (3), Install the docs extra for the xlsx parser (5).
- Local Python 3.11 with SQLite and PostgreSQL 14 ran all fifteen checkpoint items, including the S1 freeze, the generated audience cases and native plans. All fifteen passed. On Python 3.15 the same six earlier lexical and plan controls per backend passed for SQLite, PostgreSQL 14 and PostgreSQL 19. The audience cases additionally passed on SQLite and PostgreSQL 18. Tests use local disposable databases and synthetic data.
- `uv run pytest --no-cov -q -k "noninterference or refusals" tests/contract/test_retrieval_index.py` ran the same four cases on SQLite and PostgreSQL 19 against a diagnostic copy of this head and then against the original package. The diagnostic copy gave 2 failed and 2 passed. The delivered package gave 4 passed. The only mutation divided the rank by `avg(length(body))` for the tenant.
- `uv run pytest --no-cov -q tests/integration/test_type_registry.py::test_preview_dry_run_and_denial_write_only_the_governance_decision tests/contract/test_retrieval_index.py::test_domain_inventory_detects_a_projection_write` passed all four items after the inventory correction.
- Checkpoint 1 Foundation CI on `307c7c6da1dd8ff7718db2d8cd72eac4342c71ef` completed successfully on attempt 1. All 26 jobs passed. The longest core job took 13m 30s, complete PostgreSQL 16m 22s, and proof 4m 46s. [Foundation run 47110632840](https://github.com/FBAMBOO/eaief-product/actions/runs/47110632840/attempts/1)

The complete hosted job table is in the current verification section above.

#### Not run or not verified

Vector, fusion, reranking, live source verification, Q02 and hosted Windows extension loading are open. Hosted checkpoint 1 timings are recorded above. The 100 dedicated proof items are excluded by the normal default selection. Their hosted jobs run separately.

#### Deviations from the design

The five additive, defaulted contract fields above preserve the earlier wire shapes. The PostgreSQL posting index supports restricted-role lookups under forced RLS. The direct GIN candidate did not qualify under the restricted plan. No change to existing deadlines, job layout or supported platforms.

#### Defects investigated

| Trigger | Raw observation | Delivered result and separate control |
|---|---|---|
| Eight excluded rows added to native SQLite BM25 | First readable score changed from `-1.3017751479289943e-06` to `-1.4230271668822772e-06`. | The shipped rank uses only the query and eligible segment. The ordinary positive hit remains. |
| Shared-length normalization in a diagnostic copy of each adapter | The portable differential failed on both SQLite and PostgreSQL. First score changed from `0.03333333333333333` to `0.02564102564102564` with the same identity, count and shortfall. Two independent positive/refusal controls on that copy passed. | On a separately loaded diagnostic copy of the final head, the same two failures reproduced on SQLite and PostgreSQL 19. The unchanged head then passed all four items. The corrected first score was `0.6666666666666666` in both arms. Every paired canonical observation matched. The absent and hidden-only queries returned zero. |
| WP-05 dry-run table inventory after migration 0005 | The SQLite inventory selected PostgreSQL's posting table and raised `sqlite3.OperationalError: no such table: index_postings`. | The original SQLite and PostgreSQL dry-run/denial cases and two separate write controls passed. The inventory verifies the physical table list and hashes every SQLite FTS5 backing table or the PostgreSQL postings. |
| Selective PostgreSQL query under forced RLS | The rare word returned the right segment with a sequential `index_segments` scan on PostgreSQL 18. | The same returned segment used `index_postings_pkey` on PostgreSQL 14.25 and 19.0, and FTS5 MATCH on SQLite. Local times were 0.122 s, 0.063 s and 0.068 s respectively. The test bound is five seconds. |

The ranking search examined SQLite 3.50.4 BM25 and PostgreSQL 14.18 document-local ranking. The parallel containment search examined pgvector 0.8.7 and sqlite-vec 0.1.6 exact scalar distance and their tests. Further investigations examined PostgreSQL 18.0 index qualification under RLS, native lexeme extraction, and SQLite 3.50.4 external-content storage alongside SQLAlchemy 2.1.9 physical schema reflection. The record includes the search terms, source and test links, applicability limits, the plan-reader correction and the legacy behaviours retained and replaced. [Investigation record](https://github.com/FBAMBOO/eaief-product/blob/wp/07-retrieval-indexing/docs/development/wp-07-investigations.md)

#### Dependencies added

None at this checkpoint. Extension binaries used for availability probes stayed outside the repository.

#### Known limitations and follow-ups

The remaining work is the vector extra and required hosted cells, deterministic embedder and embedder/reranker kits, source ACL re-verification, fusion, live capture, catalogue and relation methods, stored plans/results and reread checks, notice consumption and store-only rebuild proof. Q02 and its frozen thresholds, all ten mutations, additional method scale proofs, and the two WP-06 observations in their own commit remain open. Ruling 41(e) applies to any hosted administrative-deadline recurrence. Independent review and merge authorization follow the completed work package. [Task card](https://github.com/FBAMBOO/eaief-product/issues/27) · [User guide](https://github.com/FBAMBOO/eaief-product/blob/wp/07-retrieval-indexing/docs/user/retrieval.md)


</details>
