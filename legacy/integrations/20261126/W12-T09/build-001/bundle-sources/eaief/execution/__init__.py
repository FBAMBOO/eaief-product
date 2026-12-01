"""Native execution ports of the internally integrated action-contract build."""
from hashlib import sha256

from ._native import Broker, FIELDS, check, pin, typed
from ._contract import BoundConditionalSource as ConditionalSource, SCHEMA, adopt


def install_contract_schema(admin):
    """Add the approved source contract schema after the two native roles have been provisioned."""
    version=sha256(SCHEMA.encode("utf8")).hexdigest()
    with admin.transaction():
        admin.execute("SELECT pg_advisory_xact_lock(hashtextextended('eaief_exec/contract-schema',0))")
        admin.execute("""CREATE TABLE IF NOT EXISTS eaief_exec.contract_migrations(
            name text PRIMARY KEY, digest text NOT NULL)""")
        applied=admin.execute("SELECT digest FROM eaief_exec.contract_migrations WHERE name='native-action-contract-v1'").fetchone()
        if applied:
            if applied[0]!=version or admin.execute("SELECT to_regclass('eaief_exec.adopted_intents')").fetchone()[0] is None:
                raise ValueError("The prior migration does not match the integration")
            return version
        admin.execute(SCHEMA)
        admin.execute("INSERT INTO eaief_exec.contract_migrations VALUES('native-action-contract-v1',%s)",(version,))
    return version
