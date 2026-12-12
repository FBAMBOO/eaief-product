"""Exercise claim lifetimes when a PostgreSQL session loses a reply."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from eaief.adapters.storage import SQLStore
from eaief.kernel.clock import SystemClock
from eaief.ports.action_storage import TargetClaimBusy

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.mark.parametrize("outcome", ["acquired", "busy", "acquire_lost", "release_lost"])
async def test_session_claim_preserves_only_connections_with_a_known_lock_state(outcome):
    connection = AsyncMock(spec=AsyncConnection)
    connection.scalar.return_value = outcome != "busy"
    if outcome == "acquire_lost":
        connection.scalar.side_effect = OSError("Synthetic acquisition reply lost")
    if outcome == "release_lost":
        connection.execute.side_effect = OSError("Synthetic release reply lost")
    discarded_at_exit = []

    @asynccontextmanager
    async def checkout():
        try:
            yield connection
        finally:
            discarded_at_exit.append(connection.invalidate.await_count)

    engine = Mock(spec=AsyncEngine)
    engine.dialect.name = "postgresql"
    engine.connect.side_effect = checkout
    entered = []
    store = SQLStore(engine, SystemClock(), claim_capacity=1)
    claim = store.target_claim("workshop target")
    if outcome == "acquired":
        async with claim:
            with pytest.raises(TargetClaimBusy):
                async with store.target_claim("another target"):
                    pytest.fail("The store did not bound detached sessions.")
            entered.append(True)
    else:
        with pytest.raises(TargetClaimBusy if outcome == "busy" else OSError):
            async with claim:
                entered.append(True)

    assert entered == ([True] if outcome in ("acquired", "release_lost") else [])
    assert discarded_at_exit == [int(outcome in ("acquire_lost", "release_lost"))]
    connection.execution_options.assert_awaited_once_with(isolation_level="AUTOCOMMIT")
    connection.run_sync.assert_awaited_once_with(Connection.detach)
    assert [call[0] for call in connection.mock_calls[:3]] == [
        "execution_options",
        "run_sync",
        "scalar",
    ]
    connection.scalar.assert_awaited_once()
    statement, key = connection.scalar.await_args.args
    assert str(statement) == "SELECT pg_try_advisory_lock(:k)"
    if entered:
        connection.execute.assert_awaited_once()
        release, released_key = connection.execute.await_args.args
        assert str(release) == "SELECT pg_advisory_unlock(:k)" and released_key == key
    else:
        connection.execute.assert_not_awaited()

    # A failed advisory operation must return the store's detached-session slot too.
    connection.scalar.side_effect = connection.execute.side_effect = None
    connection.scalar.return_value = True
    async with store.target_claim("replacement target"):
        assert connection.scalar.await_count == 2
