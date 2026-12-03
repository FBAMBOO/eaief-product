# Ruling 43 regression and positive controls

The complete collected node IDs cover SQLite and PostgreSQL. The original ordinary writer test also checks the configured three-second ceiling. The coverage gate controls call the project's pytest session-finish hook with the 85% model floor. The measured raw and delivered observations are in [publication-observations.json](publication-observations.json).

- `tests/contract/test_repository_checks.py::test_model_coverage_gate_withholds_below_floor_and_accepts_control[lines0-1]`
- `tests/contract/test_repository_checks.py::test_model_coverage_gate_withholds_below_floor_and_accepts_control[lines1-0]`
- `tests/contract/test_repository_checks.py::test_only_controller_checks_model_coverage_after_both_workers_save`
- `tests/integration/test_retrieval_plans.py::test_ordinary_writer_finishes_while_native_plan_reaches_its_deadline[asyncio-sqlite]`
- `tests/integration/test_retrieval_plans.py::test_ordinary_writer_finishes_while_native_plan_reaches_its_deadline[asyncio-postgres]`
- `tests/integration/test_retrieval_plans.py::test_plan_discards_projection_changed_between_ranking_and_publication[asyncio-sqlite]`
- `tests/integration/test_retrieval_plans.py::test_plan_discards_projection_changed_between_ranking_and_publication[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_eight_plans_publish_their_first_observation[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_eight_plans_publish_their_first_observation[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_ordinary_decisions_between_read_and_publish_preserve_the_hit[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_ordinary_decisions_between_read_and_publish_preserve_the_hit[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-sqlite-withdrawn]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-sqlite-hidden]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-sqlite-acl]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-sqlite-classification]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-sqlite-projection]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-postgres-withdrawn]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-postgres-hidden]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-postgres-acl]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-postgres-classification]`
- `tests/integration/test_retrieval_publication.py::test_changed_hit_is_withheld_and_unchanged_sibling_publishes[asyncio-postgres-projection]`
- `tests/integration/test_retrieval_publication.py::test_changed_policy_denies_prepared_result[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_changed_policy_denies_prepared_result[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_two_changed_observations_store_one_unavailable_receipt[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_two_changed_observations_store_one_unavailable_receipt[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_unrelated_projection_update_preserves_first_ranking[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_unrelated_projection_update_preserves_first_ranking[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_replaced_vector_is_reread_before_its_score_is_published[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_replaced_vector_is_reread_before_its_score_is_published[asyncio-postgres]`
- `tests/integration/test_retrieval_publication.py::test_two_authority_changes_deny_without_a_third_preparation[asyncio-sqlite]`
- `tests/integration/test_retrieval_publication.py::test_two_authority_changes_deny_without_a_third_preparation[asyncio-postgres]`
