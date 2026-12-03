"""Current logical SQLAlchemy Core model used by the adapters and Alembic check."""

from .migrations.catalogue_schema import catalogue_tables
from .migrations.initial_schema import initial_metadata
from .migrations.policy_schema import policy_tables
from .migrations.retrieval_schema import retrieval_tables
from .migrations.source_schema import source_tables

metadata = initial_metadata()
retrieval_indexes = retrieval_tables(metadata)
source_indexes = source_tables(metadata)
catalogue_indexes = catalogue_tables(metadata)
policy_bundles, security_state = policy_tables(metadata)
revisions = metadata.tables["revisions"]
bindings = metadata.tables["request_bindings"]
leases = metadata.tables["leases"]
outbox = metadata.tables["outbox"]
audit_entries = metadata.tables["audit_entries"]
audit_heads = metadata.tables["audit_heads"]
