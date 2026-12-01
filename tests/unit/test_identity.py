from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from eaief.kernel.clock import ControllableClock, SystemClock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import IdGenerator, parse_id
from eaief.kernel.refs import Ref

pytestmark = pytest.mark.unit


def test_clock_and_monotonic_uuid7():
    local = datetime(2025, 1, 1, 3, 0, 0, 123456, tzinfo=timezone(timedelta(hours=3)))
    clock = ControllableClock(local)
    assert clock.now() == datetime(2025, 1, 1, 0, 0, 0, 123456, tzinfo=UTC)
    assert clock.now().tzinfo is UTC
    assert SystemClock().now().tzinfo is UTC
    generator = IdGenerator(clock)
    ids = [generator.new("tsk") for _ in range(200)]
    clock.advance(timedelta(milliseconds=2))
    ids.append(generator.new("tsk"))
    clock.set(local)
    ids.append(generator.new("tsk"))
    assert ids == sorted(set(ids))
    raw = parse_id(ids[0], expected_prefix="tsk")
    assert raw.version == 7
    assert raw.bytes[8] >> 6 == 2
    assert int.from_bytes(raw.bytes[:6], "big") == 1_735_689_600_123
    assert int.from_bytes(parse_id(ids[-1]).bytes[:6], "big") == 1_735_689_600_125


def test_generator_handles_concurrent_callers():
    generator = IdGenerator(ControllableClock(datetime(2025, 3, 1, tzinfo=UTC)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        values = set(pool.map(generator.new, ["obj"] * 256))
    assert len(values) == 256
    assert all(parse_id(value, expected_prefix="obj").version == 7 for value in values)


@pytest.mark.parametrize("prefix", ["", "SRC", "src_", "1src", "src/x", "café"])
def test_prefix_validation(prefix):
    generator = IdGenerator(ControllableClock(datetime(2025, 1, 1, tzinfo=UTC)))
    with pytest.raises(InvalidValue):
        generator.new(prefix)
    with pytest.raises(InvalidValue):
        parse_id(f"{prefix}_{uuid4()}")


def test_uuid_shape_and_expected_prefix():
    generator = IdGenerator(ControllableClock(datetime(2025, 1, 1, tzinfo=UTC)))
    value = generator.new("src")
    raw = parse_id(value, expected_prefix="src")
    for invalid in (value.upper(), f"src_{raw.hex}", f"src_{uuid4()}", "src_missing", "src"):
        with pytest.raises(InvalidValue):
            parse_id(invalid)
    with pytest.raises(InvalidValue):
        parse_id(value, expected_prefix="tsk")
    non_rfc_variant = UUID(int=raw.int & ~(3 << 62))
    with pytest.raises(InvalidValue):
        parse_id(f"src_{non_rfc_variant}")


def test_invalid_clock_and_timestamp():
    with pytest.raises(InvalidValue):
        ControllableClock(datetime(2025, 1, 1))
    clock = ControllableClock(datetime(1969, 1, 1, tzinfo=UTC))
    with pytest.raises(InvalidValue):
        IdGenerator(clock).new("ctx")


def test_ref_binds_tenant_kind_id_and_revision():
    generator = IdGenerator(ControllableClock(datetime(2025, 1, 1, tzinfo=UTC)))
    ref = Ref("source", generator.new("src"), 1, "tenant-a")
    assert replace(ref, revision=2).revision == 2
    for bad in (
        {"kind": "unregistered"},
        {"tenant": " "},
        {"revision": 0},
        {"revision": True},
        {"id": "x"},
        {"id": generator.new("tsk")},
    ):
        with pytest.raises(InvalidValue):
            replace(ref, **bad)
    with pytest.raises(FrozenInstanceError):
        ref.tenant = "tenant-b"


def test_request_context_snapshots_identity_and_policy_attributes():
    attributes = {"access": {"regions": ["north"]}, "score": 0.5, "active": True, "limit": None}
    ctx = RequestContext(
        "tenant-a",
        "reader",
        frozenset({"analyst"}),
        attributes,
        "audit",
        "request-a",
        "trace-a",
        ControlMode.HYBRID,
    )
    attributes["access"]["regions"].append("south")
    assert ctx.attributes["access"]["regions"] == ("north",)
    with pytest.raises(TypeError):
        ctx.attributes["access"]["regions"] = ("new",)
    with pytest.raises(FrozenInstanceError):
        ctx.tenant = "tenant-b"
    for bad in (
        {"tenant": ""},
        {"purpose": " "},
        {"roles": {" "}},
        {"roles": "user"},
        {"control_mode": "guess"},
        {"attributes": {"number": float("nan")}},
        {"attributes": {5: True}},
    ):
        with pytest.raises(InvalidValue):
            replace(ctx, **bad)


def test_context_rejects_cycles_and_accepts_repeated_shared_values():
    attributes = {}
    attributes["self"] = attributes

    def create(values):
        return RequestContext(
            "sample", "reader", frozenset(), values, "audit", "r", "t", ControlMode.HYBRID
        )

    with pytest.raises(InvalidValue, match="acyclic"):
        create(attributes)
    with pytest.raises(InvalidValue, match="JSON object"):
        create(["invalid"])
    shared = {"level": 2}
    assert create({"a": shared, "b": shared}).attributes["a"] == {"level": 2}


def test_exhausted_uuid_sequence_recovers_on_next_clock_tick(monkeypatch):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    generator = IdGenerator(clock)
    first = generator.new("tsk")
    # Place the generator at the last representable counter without issuing 2**73 IDs.
    monkeypatch.setattr(generator, "_sequence", (1 << 74) - 1)
    with pytest.raises(InvalidValue, match="exhausted"):
        generator.new("tsk")
    clock.advance(timedelta(milliseconds=1))
    assert first < generator.new("tsk")
    with pytest.raises(InvalidValue):
        parse_id(None)
