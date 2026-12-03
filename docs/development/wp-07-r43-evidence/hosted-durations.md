# Foundation timings on checkpoint 3

Run 47189916893 completed on attempt 1 at `ee307326f25750869f834cb8c9501d85c23415b0`. Each value is elapsed wall time from the final job record. [Completed run](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/attempts/1)

| Job | Outcome | Seconds | Limit | Headroom |
|---|---|---:|---:|---:|
| [Build and frozen export](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238440) | success | 20 | — | — |
| [Dependency review and licence inventory](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238425) | success | 9 | — | — |
| [Lint and format](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238385) | success | 11 | — | — |
| [Native Cedar policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238733) | success | 13 | — | — |
| [PDF and Office parser conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238143) | success | 15 | — | — |
| [PostgreSQL 14 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239043) | failure | 500 | 1140 | 640 |
| [PostgreSQL 14 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238850) | success | 828 | 1140 | 312 |
| [PostgreSQL 19 (Python 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239084) | success | 408 | 1140 | 732 |
| [PostgreSQL 19 (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238469) | success | 664 | 1140 | 476 |
| [PostgreSQL 19 proof (Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238660) | success | 220 | 900 | 680 |
| [Real OPA policy conformance](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552237969) | success | 14 | — | — |
| [SQLite proof (ubuntu-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238625) | success | 185 | 900 | 715 |
| [SQLite proof (windows-latest, Python 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238042) | success | 192 | 900 | 708 |
| [Strict types](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238256) | success | 26 | — | — |
| [Tests (ubuntu-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238620) | success | 359 | 900 | 541 |
| [Tests (ubuntu-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239445) | success | 246 | 900 | 654 |
| [Tests (ubuntu-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238908) | success | 373 | 900 | 527 |
| [Tests (ubuntu-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238573) | success | 318 | 900 | 582 |
| [Tests (ubuntu-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238738) | success | 436 | 900 | 464 |
| [Tests (windows-latest, 3.11)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239346) | success | 476 | 900 | 424 |
| [Tests (windows-latest, 3.12)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238889) | success | 331 | 900 | 569 |
| [Tests (windows-latest, 3.13)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238800) | success | 618 | 900 | 282 |
| [Tests (windows-latest, 3.14)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238471) | success | 410 | 900 | 490 |
| [Tests (windows-latest, 3.15)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238962) | success | 484 | 900 | 416 |
| [Wheel smoke (ubuntu-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552504633) | success | 19 | — | — |
| [Wheel smoke (windows-latest)](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552504712) | success | 44 | — | — |

## PostgreSQL 14 complete jobs

Python 3.11 took 500 s (failure). [Original job](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239043)

Python 3.15 took 828 s (success). [Original job](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238850)

The Python 3.11 process exited during coverage finalization before the post-test item reporter ran. Its 25 item times are unavailable.

| Rank | Python 3.11, seconds and item | Python 3.15, seconds and item |
|---:|---|---|
| 1 | — | 14.005 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-6]` |
| 2 | — | 13.829 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-0]` |
| 3 | — | 13.706 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite--6]` |
| 4 | — | 12.459 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-6]` |
| 5 | — | 12.352 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres--6]` |
| 6 | — | 12.332 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-0]` |
| 7 | — | 11.294 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-local-model]` |
| 8 | — | 11.271 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-local-model]` |
| 9 | — | 10.756 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-local-model]` |
| 10 | — | 10.724 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-sqlite]` |
| 11 | — | 10.579 s · `tests.contract.test_domain_contracts::test_contract_cli_exports_independently_and_compares_files` |
| 12 | — | 10.540 s · `tests.perf.test_retrieval_lexical::test_selective_query_uses_native_indexes_over_ten_thousand_segments[asyncio-postgres]` |
| 13 | — | 10.228 s · `tests.contract.test_domain_contracts::test_contract_cli_reports_a_removed_property_as_breaking` |
| 14 | — | 10.205 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-postgres]` |
| 15 | — | 10.195 s · `tests.security.test_policy_storage::test_raw_postgres_rls_rejects_foreign_rows_with_own_control[asyncio-identity]` |
| 16 | — | 10.195 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-local-model]` |
| 17 | — | 10.188 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-without-model]` |
| 18 | — | 9.955 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-without-model]` |
| 19 | — | 9.937 s · `tests.integration.test_catalogue_generated::test_stored_catalogue_histories_match_on_each_store[asyncio-postgres]` |
| 20 | — | 9.502 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-without-model]` |
| 21 | — | 9.443 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-without-model]` |
| 22 | — | 9.297 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-7]` |
| 23 | — | 9.292 s · `tests.integration.test_catalogue_generated::test_stored_catalogue_histories_match_on_each_store[asyncio-sqlite]` |
| 24 | — | 9.289 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-0]` |
| 25 | — | 9.285 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-postgres-7]` |

## PostgreSQL 19 complete jobs

Python 3.11 took 408 s (success). [Original job](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552239084)

Python 3.15 took 664 s (success). [Original job](https://github.com/FBAMBOO/eaief-product/actions/runs/47189916893/job/144552238469)

| Rank | Python 3.11, seconds and item | Python 3.15, seconds and item |
|---:|---|---|
| 1 | 11.670 s · `tests.security.test_policy_storage::test_raw_postgres_rls_rejects_foreign_rows_with_own_control[asyncio-identity]` | 11.113 s · `tests.security.test_policy_storage::test_raw_postgres_rls_rejects_foreign_rows_with_own_control[asyncio-identity]` |
| 2 | 10.316 s · `tests.acceptance.test_catalogue_findings::test_041_requested_pair_has_no_applicable_final_finding[asyncio-postgres]` | 10.195 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite--6]` |
| 3 | 6.183 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-0]` | 10.112 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-6]` |
| 4 | 6.107 s · `tests.integration.test_retrieval_sources::test_acl_obligation_checks_candidates_before_ranking_with_sibling_and_bound[asyncio-postgres]` | 9.866 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-0]` |
| 5 | 6.085 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite-6]` | 9.528 s · `tests.acceptance.test_catalogue_findings::test_041_requested_pair_has_no_applicable_final_finding[asyncio-postgres]` |
| 6 | 6.054 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-sqlite--6]` | 9.059 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres--6]` |
| 7 | 5.973 s · `tests.integration.test_retrieval_sources::test_acl_obligation_checks_candidates_before_ranking_with_sibling_and_bound[asyncio-sqlite]` | 8.123 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-0]` |
| 8 | 5.903 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-6]` | 7.807 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-local-model]` |
| 9 | 5.891 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-0]` | 7.795 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres-6]` |
| 10 | 5.741 s · `tests.integration.test_catalogue_oracle::test_generated_histories_equal_enumeration_at_microsecond_boundaries[asyncio-postgres--6]` | 7.793 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-local-model]` |
| 11 | 5.525 s · `tests.integration.test_offline_recovery_cli::test_postgres_operator_cli_reports_both_revisions[asyncio]` | 7.693 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-local-model]` |
| 12 | 5.397 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-postgres]` | 7.676 s · `tests.acceptance.test_retrieval_relevance::test_shipped_methods_meet_frozen_thresholds[postgres-1]` |
| 13 | 5.316 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-sqlite]` | 7.541 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-local-model]` |
| 14 | 5.027 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range0-local-model]` | 7.484 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-postgres-7]` |
| 15 | 5.008 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-local-model]` | 7.418 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-sqlite]` |
| 16 | 4.978 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-local-model]` | 7.264 s · `tests.acceptance.test_retrieval_relevance::test_shipped_methods_meet_frozen_thresholds[postgres-holdout-1]` |
| 17 | 4.926 s · `tests.integration.test_offline_recovery_cli::test_operator_cli_restores_administration_and_replays_only_identifier[asyncio]` | 7.223 s · `tests.integration.test_catalogue_generated::test_stored_catalogue_histories_match_on_each_store[asyncio-sqlite]` |
| 18 | 4.763 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-local-model]` | 7.165 s · `tests.integration.test_catalogue_generated::test_stored_catalogue_histories_match_on_each_store[asyncio-postgres]` |
| 19 | 4.679 s · `tests.contract.test_proof_selection::test_default_and_proof_partition_the_whole_suite` | 7.031 s · `tests.integration.test_type_registry::test_preview_equals_persisted_apply_for_generated_mappings_and_payloads[asyncio-postgres]` |
| 20 | 4.611 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-3]` | 7.025 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-postgres-0]` |
| 21 | 4.507 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-7]` | 7.002 s · `tests.contract.test_proof_selection::test_default_and_proof_partition_the_whole_suite` |
| 22 | 4.468 s · `tests.integration.test_catalogue_generated::test_stored_catalogue_histories_match_on_each_store[asyncio-postgres]` | 6.958 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-without-model]` |
| 23 | 4.437 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-postgres-known_range1-without-model]` | 6.948 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-sqlite-2]` |
| 24 | 4.429 s · `tests.integration.test_catalogue_generated::test_generated_source_histories_match_independent_enumeration[asyncio-postgres-2]` | 6.891 s · `tests.acceptance.test_retrieval_relevance::test_shipped_methods_meet_frozen_thresholds[postgres-development-1]` |
| 25 | 4.422 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range1-without-model]` | 6.880 s · `tests.acceptance.test_catalogue_identity::test_every_distinct_pair_and_authoritative_link_through_resolve[asyncio-sqlite-known_range0-without-model]` |
