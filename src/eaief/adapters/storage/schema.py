"""Current logical SQLAlchemy Core model used by the adapters and Alembic check."""

from .migrations.action_schema import action_tables
from .migrations.budget_schema import budget_tables
from .migrations.catalogue_schema import catalogue_tables
from .migrations.context_links import context_links
from .migrations.context_schema import context_tables
from .migrations.delivery_schema import delivery_tables
from .migrations.initial_schema import initial_metadata
from .migrations.knowledge_schema import knowledge_tables
from .migrations.policy_schema import policy_tables
from .migrations.retrieval_schema import retrieval_tables
from .migrations.source_schema import source_tables
from .migrations.workflow_schema import workflow_tables

metadata = initial_metadata()
knowledge_indexes = knowledge_tables(metadata)
workflow_indexes = workflow_tables(metadata)
action_indexes = action_tables(metadata)
delivery_indexes = delivery_tables(metadata)
context_indexes = context_tables(metadata)
reference_links = context_links(metadata)
budget_indexes = budget_tables(metadata)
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
