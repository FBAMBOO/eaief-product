"""A one-connection fixture whose entire accept lifetime fits inside a resource measurement."""

import asyncio
import socket
from contextlib import asynccontextmanager, suppress


@asynccontextmanager
async def single_connection(serve):
    """Join the fixture's only accept and handler before the caller counts live tasks again."""
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setblocking(False)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        async def accept_one():
            conn, _ = await loop.sock_accept(listener)
            try:
                reader, writer = await asyncio.open_connection(sock=conn)
            except BaseException:
                conn.close()
                raise
            try:
                await serve(reader, writer)
            finally:
                writer.close()
                await writer.wait_closed()

        handler = asyncio.create_task(accept_one())
        try:
            yield listener.getsockname()[1]
        except BaseException:
            handler.cancel()
            with suppress(asyncio.CancelledError):
                await handler
            raise
        else:
            await handler
