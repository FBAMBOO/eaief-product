"""Small synthetic wire fixtures shared by the domain and adapter suites."""

from datetime import UTC, datetime

import pytest

from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator


@pytest.fixture
def revisions():
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ids = IdGenerator(clock)

    def revision(prefix):
        return dict(
            id=ids.new(prefix),
            tenant="workshop",
            revision=1,
            created_at=clock.now().isoformat(),
            created_by="curator",
        )

    return revision
