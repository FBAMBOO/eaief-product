"""Application bootstrap interface shared by the CLI and future interfaces."""

from eaief.services.admin import ConfigurationError as ConfigurationError
from eaief.services.admin import EAIEFError as EAIEFError
from eaief.services.admin import configuration_json as configuration_json
from eaief.services.registry import InvalidValue as InvalidValue
from eaief.services.registry import compatibility as compatibility
from eaief.services.registry import export_contracts as export_contracts
from eaief.services.registry import read_bundle as read_bundle


def storage_operation(action: str, database: str, tenant: str | None = None) -> str:
    """Run the installed storage operator command or raise a public, redacted problem."""
    from collections.abc import Awaitable, Callable
    from importlib.metadata import distribution
    from typing import cast

    import anyio

    entry = distribution("eaief").entry_points.select(group="eaief.storage", name="sql")
    function = cast(Callable[[str, str, str | None], Awaitable[str]], next(iter(entry)).load())
    return anyio.run(function, action, database, tenant)


def recover_administrator(
    database: str,
    tenant: str,
    principal: str,
    name: str,
    request_id: str,
    revision: str | None,
    role: str | None,
    packaged_policy: bool = False,
) -> str:
    """Run the direct-store recovery composition outside of the credentialed service interface."""
    from importlib.metadata import distribution
    from typing import cast

    import anyio

    from eaief.services.admin import StoreOpener, recover_database

    entries = distribution("eaief").entry_points.select(group="eaief.storage", name="open")
    opener = cast(StoreOpener, next(iter(entries)).load())
    return anyio.run(
        recover_database,
        opener,
        database,
        tenant,
        principal,
        name,
        request_id,
        revision,
        role,
        packaged_policy,
    )
