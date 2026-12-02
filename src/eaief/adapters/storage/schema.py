"""Current logical SQLAlchemy Core model used by the adapters and Alembic check."""

from .migrations.initial_schema import initial_metadata

metadata = initial_metadata()
revisions = metadata.tables["revisions"]
bindings = metadata.tables["request_bindings"]
leases = metadata.tables["leases"]
outbox = metadata.tables["outbox"]
audit_entries = metadata.tables["audit_entries"]
audit_heads = metadata.tables["audit_heads"]
