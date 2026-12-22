"""The preservation worker ends expired holds under each tenant's maintenance principal."""

from dataclasses import dataclass, replace

import anyio
from pydantic import BaseModel, ConfigDict, Field

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, EAIEFError, OperationTimeout
from eaief.kernel.refs import Ref

from .holds import Holds


class ExpirySettings(BaseModel):
    """Configuration data for the worker: seconds between passes and holds per transaction."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    interval_seconds: float = Field(gt=0)
    page: int = Field(gt=0)
    close_seconds: float = Field(default=30, gt=0)


@dataclass(frozen=True)
class ExpiryPass:
    """Holds ended per tenant in one pass, and the error codes of tenants that did not finish."""

    ended: dict[str, int]
    failed: dict[str, str]


class HoldExpiry:
    """Call `Holds.expire` until nothing is due, then wait the configured interval.

    Each call is its own transaction under a fresh request identifier, so a stopped worker loses
    at most an uncommitted page and a restarted or second worker on the same store picks up what
    is still due. A hold another worker ended first is a conflict for this pass only.
    """

    def __init__(
        self, holds: Holds, maintenance: tuple[RequestContext, ...], settings: ExpirySettings
    ) -> None:
        if (
            not maintenance
            or len({c.tenant for c in maintenance}) != len(maintenance)
            or any(c.principal != holds.maintenance for c in maintenance)
        ):
            raise ConfigurationError(
                "Configure one maintenance context per tenant for the configured principal."
            )
        self.holds = holds
        self.maintenance = maintenance
        self.settings = settings
        self._closed = False
        self._scope: anyio.CancelScope | None = None
        self._pause: anyio.CancelScope | None = None
        self._done = anyio.Event()

    async def tick(self) -> ExpiryPass:
        ended: dict[str, int] = {}
        failed: dict[str, str] = {}
        for ctx in self.maintenance:
            tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
            ended[ctx.tenant] = 0
            try:
                while True:
                    request = replace(ctx, request_id=self.holds.policy.ids.new("req"))
                    count = await self.holds.expire(request, tenant, self.settings.page)
                    if count == 0:
                        break
                    ended[ctx.tenant] += count
            except EAIEFError as exc:
                failed[ctx.tenant] = exc.code
        return ExpiryPass(ended, failed)

    async def serve(self) -> None:
        """Run passes until `close`; an expiry that is due waits at most one interval."""
        if self._closed or self._scope is not None:
            raise ConfigurationError("The worker has closed or is already serving.")
        try:
            with anyio.CancelScope() as self._scope:
                while not self._closed:
                    await self.tick()
                    with anyio.CancelScope() as self._pause:
                        if not self._closed:
                            await anyio.sleep(self.settings.interval_seconds)
                    self._pause = None
        finally:
            self._done.set()

    async def close(self) -> None:
        """Stop after the pass in progress; cancel it only when it outlasts the deadline."""
        self._closed = True
        if self._scope is None:
            return
        if self._pause is not None:
            self._pause.cancel()
        try:
            with anyio.fail_after(self.settings.close_seconds):
                await self._done.wait()
        except TimeoutError:
            self._scope.cancel()
            raise OperationTimeout("Worker shutdown exceeded the configured deadline.") from None
