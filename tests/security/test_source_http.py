"""Checks for bounded, allow-listed outbound requests using only synthetic routes."""

import gzip

import anyio
import pytest

from eaief.adapters.http import HTTPClient, Limits
from eaief.kernel.errors import ConfigurationError, DeliveryFailed

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("http-destinations"),
]
PUBLIC = "64.0.0.1"


class Reply:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.writes = bytearray()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def send(self, data):
        self.writes.extend(data)

    async def receive(self, size):
        if not self.chunks:
            raise anyio.EndOfStream
        value = self.chunks.pop(0)
        if len(value) > size:
            self.chunks.insert(0, value[size:])
        return value[:size]


def response(body=b"ok", fields=b"", status=b"200 OK"):
    return Reply(
        [
            b"HTTP/1.1 "
            + status
            + b"\r\n"
            + fields
            + b"Content-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n",
            body,
        ]
    )


class Route:
    def __init__(self, monkeypatch):
        self.replies = []
        self.answers = [(PUBLIC,)]
        self.resolved = []
        self.dials = []
        monkeypatch.setattr(anyio, "connect_tcp", self.connect)

    async def resolve(self, host, port):
        self.resolved.append((host, port))
        return self.answers.pop(0)

    async def connect(self, address, port, **options):
        self.dials.append((address, port, options))
        return self.replies.pop(0)

    def client(self, hosts=(".example",), limits=None, **options):
        return HTTPClient(frozenset(hosts), limits or Limits(), resolver=self.resolve, **options)


@pytest.mark.parametrize(
    "blocked",
    [
        "127.0.0.1",
        "10.1.2.3",
        "169.254.1.2",
        "100.64.0.1",
        "224.0.0.1",
        "0.0.0.0",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b:1::1",
        "2002::1",
    ],
)
async def test_public_addresses_required_for_entire_answer(monkeypatch, blocked):
    route = Route(monkeypatch)
    route.answers = [(PUBLIC, blocked), (PUBLIC,)]
    route.replies = [response()]
    client = route.client()
    with pytest.raises(DeliveryFailed):
        await client.get("https://source.example/data")
    assert route.dials == []
    assert (await client.get("https://source.example/data")).body == b"ok"
    assert route.dials == [(PUBLIC, 443, {"tls_hostname": "source.example"})]


@pytest.mark.parametrize(
    "host", ["unknown.invalid", "notexample", "2130706433", "0177.0.0.1", "0x7f000001"]
)
async def test_hosts_are_normalized_before_allow_list_and_dns(monkeypatch, host):
    route = Route(monkeypatch)
    with pytest.raises(ConfigurationError):
        await route.client().get(f"https://{host}/")
    assert not route.resolved
    if host[0].isdigit():
        with pytest.raises(ConfigurationError):
            route.client((host,))
    route.replies = [response()]
    result = await route.client((".example",)).get("https://BÜCHER.Example./")
    assert result.status == 200 and route.resolved == [("xn--bcher-kva.example", 443)]


@pytest.mark.parametrize(
    ("target", "answers"),
    [
        ("https://blocked.example/", [(PUBLIC,), ("::1",)]),
        ("https://outside.invalid/", [(PUBLIC,)]),
        ("http://source.example/", [(PUBLIC,)]),
    ],
)
async def test_each_redirect_rechecks_destination_before_dial(monkeypatch, target, answers):
    route = Route(monkeypatch)
    # An unexpected lookup has a plausible public answer so exhausting a stub cannot pass the test.
    route.answers = [*answers, (PUBLIC,)]
    route.replies = [
        response(b"", b"Location: " + target.encode() + b"\r\n", b"302 Found"),
        response(),
    ]
    client = route.client(allow_http=True)
    with pytest.raises(DeliveryFailed):
        await client.get("https://source.example/")
    expected = [("source.example", 443)]
    if target == "https://blocked.example/":
        expected.append(("blocked.example", 443))
    assert route.resolved == expected and len(route.dials) == 1
    route.answers = [(PUBLIC,), (PUBLIC,)]
    route.replies = [response(b"", b"Location: /next\r\n", b"302 Found"), response(b"next")]
    destination_stream = route.replies[-1]
    assert (await client.get("https://source.example/")).body == b"next"
    assert destination_stream.writes.startswith(b"GET /next HTTP/1.1\r\n")


async def test_redirect_limit_and_cross_origin_headers(monkeypatch):
    route = Route(monkeypatch)

    def redir():
        return response(
            b"", b"Location: https://second.example/items\r\n", b"307 Temporary Redirect"
        )

    route.replies = [redir(), redir()]
    route.answers = [(PUBLIC,)] * 2
    client = route.client(limits=Limits(redirects=1))
    with pytest.raises(DeliveryFailed):
        await client.get("https://first.example/")
    first, second, third = response(b"", b"Location: /next\r\n", b"302 Found"), redir(), response()
    route.replies = [first, second, third]
    route.answers = [(PUBLIC,)] * 3
    await route.client().get(
        "https://first.example/", {"x-source-label": "test", "authorization": "synthetic"}
    )
    for request in (first, second):
        assert (
            b"x-source-label: test" in request.writes
            and b"authorization: synthetic" in request.writes
        )
    assert b"x-source-label" not in third.writes and b"authorization" not in third.writes
    assert b"host: second.example" in third.writes


async def test_resolution_pins_numeric_peer_and_original_tls_name(monkeypatch):
    route = Route(monkeypatch)
    route.answers = [(PUBLIC,), ("::1",)]
    route.replies = [response()]
    reply = await route.client().get("https://source.example/")
    assert reply.body == b"ok" and route.resolved == [("source.example", 443)]
    assert route.dials == [(PUBLIC, 443, {"tls_hostname": "source.example"})] and route.answers == [
        ("::1",)
    ]


def chunked(*parts):
    return Reply(
        [
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
            *(f"{len(p):x}\r\n".encode() + p + b"\r\n" for p in parts),
            b"0\r\n\r\n",
        ]
    )


async def test_byte_limit_counts_stream_even_without_content_length(monkeypatch):
    route = Route(monkeypatch)
    route.replies = [chunked(b"ab", b"cd"), chunked(b"a", b"bc")]
    route.answers = [(PUBLIC,)] * 2
    client = route.client(limits=Limits(response_bytes=3))
    with pytest.raises(DeliveryFailed):
        await client.get("https://source.example/")
    assert (await client.get("https://source.example/")).raw == b"abc"


async def test_expansion_limit_and_original_gzip_bytes(monkeypatch):
    route = Route(monkeypatch)
    enc = b"Content-Encoding: gzip\r\n"
    ok = gzip.compress(b"seal", mtime=0)
    route.replies = [
        response(gzip.compress(b"sample", mtime=0), enc),
        response(ok[:-1], enc),
        response(ok + b"extra", enc),
        response(ok, enc),
    ]
    route.answers = [(PUBLIC,)] * 4
    client = route.client(limits=Limits(expanded_bytes=4))
    for _ in range(3):
        with pytest.raises(DeliveryFailed):
            await client.get("https://source.example/")
    reply = await client.get("https://source.example/")
    assert reply.raw == ok and reply.body == b"seal"


@pytest.mark.parametrize(
    "failure",
    [
        "headers",
        "encoding",
        "trailer",
        "duplicate",
        "no-location",
        "timeout",
        "secret",
        "identity-size",
    ],
)
async def test_invalid_response_refused_then_clean_control(monkeypatch, failure):
    route = Route(monkeypatch)

    class Stall(Reply):
        async def receive(self, size):
            await anyio.sleep_forever()

    class Fails(Reply):
        async def receive(self, size):
            raise ValueError("synthetic-private-value")

    route.replies = [
        {
            "headers": response(b"a", b"X: " + b"a" * 110 + b"\r\n"),
            "encoding": response(b"x", b"Content-Encoding: unknown\r\n"),
            "trailer": Reply(
                [b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nX-End: yes\r\n\r\n"]
            ),
            "duplicate": response(b"", b"ETag: one\r\nETag: two\r\n"),
            "no-location": response(b"", status=b"307 Temporary Redirect"),
            "timeout": Stall([]),
            "secret": Fails([]),
            "identity-size": response(b"seven"),
        }[failure],
        response(b"ok"),
    ]
    route.answers = [(PUBLIC,)] * 2
    client = route.client(limits=Limits(read=0.05, header_bytes=100, expanded_bytes=4))
    with pytest.raises(DeliveryFailed) as caught:
        await client.get("https://source.example/")
    assert "synthetic-private-value" not in str(caught.value)
    assert (await client.get("https://source.example/")).status == 200


async def test_loopback_fixture_exercises_wire_with_address_validation(monkeypatch):
    # The dial fixture maps one explicitly checked synthetic peer to this test's listener.
    # No external connection is possible and the client evaluates its actual address policy.
    listener = await anyio.create_tcp_listener(local_host="127.0.0.1")
    endpoint = listener.extra(anyio.abc.SocketAttribute.local_address)
    connect = anyio.connect_tcp
    observations = []
    results = [("127.0.0.1",), (PUBLIC,)]

    async def resolver(host, port):
        assert host == "fixture.example" and port == endpoint[1]
        return results.pop(0)

    async def dial(ip, port):
        assert ip == PUBLIC and port == endpoint[1]
        return await connect(endpoint[0], port)

    async def serve(stream):
        async with stream:
            data = b""
            while b"\r\n\r\n" not in data:
                data += await stream.receive(1024)
            observations.append(data)
            await stream.send(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    monkeypatch.setattr(anyio, "connect_tcp", dial)
    monkeypatch.setenv("ALL_PROXY", "http://unused.invalid/")
    client = HTTPClient(
        frozenset({"fixture.example"}), Limits(), allow_http=True, resolver=resolver
    )
    url = f"http://fixture.example:{endpoint[1]}/sample"
    async with listener, anyio.create_task_group() as group:
        group.start_soon(listener.serve, serve)
        with pytest.raises(DeliveryFailed):
            await client.get(url)
        assert not observations
        assert (await client.get(url)).body == b"ok" and len(observations) == 1
        group.cancel_scope.cancel()


async def test_conditional_304_preserves_representation_headers_without_decoding_absent_body(
    monkeypatch,
):
    route = Route(monkeypatch)
    route.answers = [(PUBLIC,)] * 3
    encoding = b'Content-Encoding: gzip\r\nETag: "edition-one"\r\n'
    conditional = response(b"", encoding, b"304 Not Modified")
    route.replies = [
        response(b"", encoding),
        conditional,
        response(gzip.compress(b"ordinary"), encoding),
    ]
    client = route.client()
    with pytest.raises(DeliveryFailed):
        await client.get("https://source.example/data")
    response304 = await client.get(
        "https://source.example/data", {"if-none-match": '"edition-one"'}
    )
    assert response304.status == 304 and response304.raw == response304.body == b""
    assert response304.headers["etag"] == '"edition-one"' and b"if-none-match" in conditional.writes
    assert (await client.get("https://source.example/data")).body == b"ordinary"


async def test_unconfigured_destination_and_reserved_framing_fail_with_control(monkeypatch):
    route = Route(monkeypatch)
    with pytest.raises(ConfigurationError):
        await route.client(()).get("https://source.example/")
    for url in (
        "https://source.example:0/",
        "https://source.example/% bad",
        "https://bad%2Eexample/",
    ):
        with pytest.raises(ConfigurationError):
            await route.client().get(url)
    assert not route.resolved
    refusal, ok = response(), response()
    route.replies = [refusal, ok]
    route.answers = [(PUBLIC,)] * 2
    client = route.client()
    with pytest.raises(DeliveryFailed):
        await client.get("https://source.example/", {"Host": "different.example"})
    assert not refusal.writes
    assert (await client.get("https://source.example/")).body == b"ok"
