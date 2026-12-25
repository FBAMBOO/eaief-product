import asyncio

import pytest


class ScriptedLoopClock:
    """Use a zero origin so each scripted tick and deadline is exactly representable."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        patch.setattr(asyncio.get_running_loop(), "time", lambda: self.now)
