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


def prepare_key_json() -> str:
    """Generate locally for the operator before opening any database."""
    import json

    from eaief.services.admin import generate_key

    key = generate_key()
    return json.dumps(
        {
            "identifier": key.identifier,
            "verifier": key.registration.verifier,
            "key": key.take().get_secret_value(),
        }
    )


def recover_administrator(
    database: str,
    tenant: str,
    principal: str,
    name: str,
    request_id: str,
    revision: str | None,
    role: str | None,
    packaged_policy: bool = False,
    key_id: str | None = None,
    verifier: str | None = None,
) -> str:
    """Run the direct-store recovery composition outside of the credentialed service interface."""
    from importlib.metadata import distribution
    from typing import cast

    import anyio

    from eaief.services.admin import KeyRegistration, StoreOpener, recover_database

    if (key_id is None) != (verifier is None):
        raise InvalidValue("Supply both the key identifier and its verifier.")
    registration = (
        KeyRegistration(key_id, verifier) if key_id is not None and verifier is not None else None
    )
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
        registration,
    )
