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


def adopt_demo_action(fixture, draft, request):
    """Admit the reference host's explicit synthetic order before its first native request."""
    install_contract_schema(fixture["admin"])
    target=request["target"]
    operation=request["operation"]
    revision=request["revision"]
    tenant=request["tenant"]
    plan=dict(draft["plan"])
    plan.update(scope=dict(plan["scope"],purpose=request["purpose"],resource_ids=[target]),
                capability_ref=dict(tenant=tenant,kind="capability",id="SIM/"+operation,revision=1),
                target_ref=dict(tenant=tenant,kind="source",id=target,revision=revision),
                expected_target_version=str(revision),parameters={"quantity":request["value"]},
                expected_effect=dict(operation=operation,target=target,before_revision=revision,after_revision=revision+1,
                                     after_value=request["value"],actor=request["actor"],epoch=request["epoch"],fence=request["fence"],
                                     draft_sha256=draft["digest"]),
                idempotency_key=request["intent"],recovery_mode="reconcile")
    return dict(request,plan_sha256=adopt(fixture["admin"],fixture["val"]["registry"],tenant,target,plan))
