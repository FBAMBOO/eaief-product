"""Own a pull-driven stream and allow cancellation during a read or between reads."""

from collections.abc import AsyncGenerator, AsyncIterator, Callable

import anyio

from eaief.kernel.errors import DeliveryFailed, InvalidValue
from eaief.model import ModelChunk


class StreamHandle(AsyncIterator[ModelChunk]):
    def __init__(
        self,
        chunks: AsyncGenerator[ModelChunk, None],
        start: Callable[[], None],
        release: Callable[[], None],
    ) -> None:
        self._chunks = chunks
        self._start = start
        self._release = release
        self._started = False
        self._closed = False
        self._scope: anyio.CancelScope | None = None
        self._finished = anyio.Event()

    async def __anext__(self) -> ModelChunk:
        if self._closed:
            raise StopAsyncIteration
        if self._scope is not None:
            raise InvalidValue("Only one consumer may advance a model stream at a time.")
        if not self._started:
            self._start()
            self._started = True
        scope = anyio.CancelScope()
        self._scope = scope
        try:
            with scope:
                chunk = await anext(self._chunks)
                if chunk.final:
                    await self._close()
                return chunk
            raise DeliveryFailed("The model stream was cancelled.")
        except BaseException:
            await self._close()
            raise
        finally:
            self._scope = None

    async def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            with anyio.CancelScope(shield=True):
                await self._chunks.aclose()
        finally:
            if self._started:
                self._release()
            self._finished.set()

    async def aclose(self) -> None:
        if self._scope is None:
            await self._close()
        else:
            self._scope.cancel()
            await self._finished.wait()

    async def cancel(self) -> None:
        await self.aclose()
