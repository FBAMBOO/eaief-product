"""Check that the required PostgreSQL acceptance cases actually ran in a hosted job."""

import sys
from pathlib import Path
from xml.etree import ElementTree

REQUIRED = {
    "test_store_conformance",
    "test_every_repository_method_is_tenant_filtered",
    "test_fifty_identical_commands_produce_one_effect",
    "test_crash_after_publish_replays_before_next_event",
    "test_audit_detects_first_damaged_sequence",
    "test_upgrade_current_and_metadata_drift",
    "test_application_sql_fails_closed_on_foreign_or_changed_scope",
    "test_tenant_function_catalogue_grants_only_explicit_execution",
    "test_tenant_function_requires_its_grant",
    "test_installed_cli_checks_the_migrated_postgres_schema",
}


def check(path: Path) -> int:
    """Count executed PostgreSQL tests and refuse missing, skipped or unsuccessful evidence."""
    cases = [
        case
        for case in ElementTree.parse(path).iter("testcase")
        if case.find("properties/property[@name='storage_backend'][@value='postgres']") is not None
    ]
    bad = [
        case.get("name")
        for case in cases
        if any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))
    ]
    missing = REQUIRED - {case.attrib["name"].split("[", 1)[0] for case in cases}
    if missing or bad:
        raise ValueError(f"Missing PostgreSQL cases {sorted(missing)}, unsuccessful cases {bad}")
    return len(cases)


if __name__ == "__main__":
    print(f"{check(Path(sys.argv[1]))} PostgreSQL tests executed successfully; 0 skipped.")
