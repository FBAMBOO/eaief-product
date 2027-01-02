"""Check that the required PostgreSQL cases ran across a hosted matrix cell."""

import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

# Independent of the workflow so a coordinated omission cannot pass the CLI check.
PARTS = (
    "contract-and-selected-acceptance",
    "selected-verification-acceptance",
    "remaining-acceptance",
    "action-acceptance",
    "suites-and-requirements",
    "action-resilience",
    "governed-integration",
    "other-tests",
    "pinned",
    "pinned-acceptance",
    "workflow-kit",
    "workflow-limits",
    "workflow-runtime",
    "workflow-spans",
    "workflow-recovery",
    "workflow-upgrade",
    "workflow-human",
    "workflow-actions",
    "workflow-action-publication",
    "workflow-repeats",
    "workflow-effects",
    "workflow-ballots",
    "workflow-interruptions",
    "workflow-reversals",
    "workflow-receipts",
    "workflow-reviews",
    "knowledge-store",
    "knowledge-use-a",
    "knowledge-use-b",
    "knowledge-use-c",
    "knowledge-lifecycle",
)

REQUIRED = {
    "test_lexical_noninterference_with_same_stored_inputs[asyncio-postgres]",
    "test_paused_projection_checks_live_head_and_preserves_visible_sibling[asyncio-postgres]",
    "test_selective_query_uses_native_indexes_over_ten_thousand_segments[asyncio-postgres]",
    "test_unfiltered_application_sql_is_scoped_on_each_table[asyncio-index_segments]",
    "test_unfiltered_application_sql_is_scoped_on_each_table[asyncio-index_positions]",
    "test_unfiltered_application_sql_is_scoped_on_each_table[asyncio-index_postings]",
    "test_store_conformance[asyncio-postgres]",
    "test_cleanup_between_snapshot_read_and_bind_preserves_ranking_view[asyncio]",
    "test_scope_rows_bounded_under_snapshot_and_mixed_load[asyncio]",
    "test_migrated_snapshot_functions_and_grants_match_fresh[asyncio]",
    "test_snapshot_binding_requires_its_own_grant[asyncio]",
    "test_binding_serialization_still_allows_one_fresh_snapshot[asyncio]",
    "test_first_snapshot_read_overlaps_committed_tenant_binding[asyncio-postgres]",
    "test_eight_plans_publish_their_first_observation[asyncio-postgres]",
    "test_store_without_native_snapshot_lends_its_read_ports[asyncio-postgres]",
    "test_retrieval_context_owns_termination[asyncio-postgres-normal]",
    "test_retrieval_context_owns_termination[asyncio-postgres-body_error]",
    "test_retrieval_context_owns_termination[asyncio-postgres-cancel]",
    "test_retrieval_context_owns_termination[asyncio-postgres-rollback]",
    "test_retrieval_context_owns_termination[asyncio-postgres-commit]",
    "test_retrieval_context_owns_termination[asyncio-postgres-ordinary_reader]",
    "test_chained_decision_binds_raw_and_delivered_effects[asyncio-postgres]",
    "test_concurrent_enforcement_produces_one_record_per_call[asyncio-postgres]",
    "test_caller_holding_writer_gets_bounded_refusal_and_rollback_control[asyncio-postgres]",
    "test_second_process_reads_active_revision_on_every_decision[asyncio-postgres]",
    "test_upgrade_populated_wp03_preserves_original_audit_bytes[asyncio-postgres]",
    "test_unfiltered_application_sql_is_scoped_on_each_table[asyncio-policy_bundles]",
    "test_unfiltered_application_sql_is_scoped_on_each_table[asyncio-security_state]",
    "test_every_repository_method_is_tenant_filtered[asyncio-postgres-append]",
    "test_every_repository_method_is_tenant_filtered[asyncio-postgres-count]",
    "test_every_repository_method_is_tenant_filtered[asyncio-postgres-get]",
    "test_every_repository_method_is_tenant_filtered[asyncio-postgres-history]",
    "test_every_repository_method_is_tenant_filtered[asyncio-postgres-list]",
    "test_fifty_identical_commands_produce_one_effect[asyncio-postgres]",
    "test_crash_after_publish_replays_before_next_event[asyncio-postgres]",
    "test_audit_detects_first_damaged_sequence[asyncio-postgres-edited-2]",
    "test_audit_detects_first_damaged_sequence[asyncio-postgres-deleted-2]",
    "test_audit_detects_first_damaged_sequence[asyncio-postgres-reordered-1]",
    "test_audit_detects_first_damaged_sequence[asyncio-postgres-truncated-3]",
    "test_audit_detects_first_damaged_sequence[asyncio-postgres-head-3]",
    "test_upgrade_current_and_metadata_drift[asyncio-postgres]",
    "test_application_sql_fails_closed_on_foreign_or_changed_scope[asyncio]",
    "test_tenant_function_catalogue_grants_only_explicit_execution[asyncio]",
    "test_tenant_function_requires_its_grant[asyncio-eaief_bind_tenant(text)]",
    "test_tenant_function_requires_its_grant[asyncio-eaief_current_tenant()]",
    "test_installed_cli_checks_the_migrated_postgres_schema[asyncio]",
}


def check(path: Path, *other_reports: Path, show_durations: bool = False) -> int:
    """Count executed PostgreSQL tests and refuse missing, skipped or unsuccessful evidence."""
    all_cases = []
    for report in (path, *other_reports):
        reported = list(ElementTree.parse(report).iter("testcase"))
        if not reported:
            raise ValueError(f"No test cases in {report.name}")
        all_cases.extend(reported)
    if show_durations:
        print("25 longest complete-suite test items (setup, call and teardown together)")
        for item in sorted(all_cases, key=lambda c: float(c.get("time", "0")), reverse=True)[:25]:
            print(f"{item.get('time', '0')}s  {item.get('classname')}::{item.get('name')}")
    cases = [
        case
        for case in all_cases
        if case.find("properties/property[@name='storage_backend'][@value='postgres']") is not None
    ]
    bad = [
        case.get("name")
        for case in cases
        if any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))
    ]
    missing = REQUIRED - {case.attrib["name"] for case in cases}
    if missing or bad:
        raise ValueError(f"Missing PostgreSQL cases {sorted(missing)}, unsuccessful cases {bad}")
    return len(cases)


def check_cell(reports: list[Path]) -> int:
    """Require one report per PostgreSQL part before checking the combined cases."""
    expected = Counter(f"postgres-{part}.xml" for part in PARTS)
    actual = Counter(path.name for path in reports)
    if actual != expected:
        missing = sorted((expected - actual).elements())
        extra = sorted((actual - expected).elements())
        raise ValueError(f"Missing PostgreSQL reports {missing}, unexpected reports {extra}")
    return check(*reports, show_durations=True)


if __name__ == "__main__":
    count = check_cell([Path(arg) for arg in sys.argv[1:]])
    print(f"{count} PostgreSQL tests executed successfully; 0 skipped.")
