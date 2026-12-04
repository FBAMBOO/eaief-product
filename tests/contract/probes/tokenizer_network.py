"""Cold tokenizer and audit controls run only in an isolated child interpreter."""

import asyncio
import ipaddress
import socket
import sys


async def use():
    events = []
    active = True

    def observe(event, args):
        if not active:
            return
        if event in {"socket.connect", "socket.sendto"}:
            address = args[1]
            if not isinstance(address, tuple):  # Local-domain socket.
                return
            host = address[0]
        elif event == "socket.getnameinfo":
            host = args[0][0]
        elif event in {"socket.getaddrinfo", "socket.gethostbyaddr", "socket.gethostbyname"}:
            host = args[0]
        else:
            return
        events.append(event)
        if isinstance(host, bytes):
            host = host.decode("ascii")
        if host is None or host.lower().rstrip(".") == "localhost":
            return
        try:
            address = ipaddress.ip_address(host)
            mapped = getattr(address, "ipv4_mapped", None)
            if address.is_loopback or (mapped is not None and mapped.is_loopback):
                return
        except ValueError:
            pass
        raise AssertionError(event)

    # Neither loop construction nor teardown is inside the measurement. No socket is replaced.
    sys.addaudithook(observe)
    try:
        assert "eaief" not in sys.modules
        from eaief.adapters.models.tokenizers import UnknownTokenizer, Utf8ByteBound
        from eaief.kernel.context import ControlMode, RequestContext

        ctx = RequestContext(
            "workshop",
            "reader",
            frozenset(),
            {},
            "count",
            "request",
            "trace",
            ControlMode.EAIEF_CONTROLLED,
        )
        assert (await Utf8ByteBound().count(ctx, "first use")).count == 9
        assert await Utf8ByteBound().truncate(ctx, "first use", 5) == "first"
        assert (await UnknownTokenizer().count(ctx, "first use")).count is None
        assert events == [], events

        loop = asyncio.get_running_loop()
        delivered = loop.create_future()
        loop.call_soon_threadsafe(delivered.set_result, True)
        assert await delivered
        assert events == [], events

        with socket.socket() as server, socket.socket() as client:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            client.connect(server.getsockname())
            connection, _ = server.accept()
            connection.close()
        assert events == ["socket.connect"]
        with socket.socket() as external:
            for operation, event in (
                (lambda: socket.getaddrinfo("outside.invalid", 443), "socket.getaddrinfo"),
                (lambda: external.connect(("192.0.2.1", 443)), "socket.connect"),
            ):
                try:
                    operation()
                except AssertionError as refused:
                    assert refused.args == (event,)
                else:
                    raise AssertionError("External network control escaped the guard")
        assert events == ["socket.connect", "socket.getaddrinfo", "socket.connect"]
    finally:
        active = False


if __name__ == "__main__":
    asyncio.run(use())
