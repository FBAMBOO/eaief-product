"""Collect the product timer from the first of the two unmodified installations."""

import hashlib
import json
import os
from contextvars import ContextVar
from pathlib import Path
from time import monotonic_ns

import pytest
from coverage import Coverage

TARGET = "test_all_shipped_model_types_are_addressable_and_registered_once"


def pytest_generate_tests(metafunc):
    if metafunc.function.__name__ == TARGET:
        metafunc.parametrize("registry_sample", range(1, 21), ids=lambda value: f"sample{value:02}")


def pytest_collection_finish(session):
    assert len(session.items) == 20
    assert all(
        item.originalname == TARGET
        and item.callspec.params["database"] == "sqlite"
        and item.callspec.params["anyio_backend"] == "asyncio"
        for item in session.items
    )


@pytest.fixture(autouse=True)
def first_install(request, registry_sample, monkeypatch, database):
    from eaief.services.policy.enforcement import _ChangePhases
    from eaief.services.registry import TypeRegistry

    assert Coverage.current() is None
    phases = []
    count = 0
    active = ContextVar("issue33_first_install", default=False)
    init = _ChangePhases.__init__
    original = TypeRegistry.install_builtins

    def capture(instance, deadline):
        init(instance, deadline)
        if active.get():
            phases.append(instance)

    async def install(registry, ctx):
        nonlocal count
        count += 1
        if count != 1:
            return await original(registry, ctx)
        token = active.set(True)
        start = monotonic_ns()
        error = None
        try:
            return await original(registry, ctx)
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            active.reset(token)
            (instance,) = phases
            row = {
                "sample": registry_sample,
                "node": request.node.nodeid,
                "fixture": hashlib.sha256(str(database.path).encode()).hexdigest(),
                "begin_ns": start,
                "end_ns": monotonic_ns(),
                "elapsed": instance.elapsed,
                "retries": instance.retries,
                "error": error,
                "coverage": False,
            }
            (Path(os.environ["ISSUE33_OUTPUT"]) / f"sample{registry_sample:02}.json").write_text(
                json.dumps(row), encoding="utf-8"
            )

    monkeypatch.setattr(_ChangePhases, "__init__", capture)
    monkeypatch.setattr(TypeRegistry, "install_builtins", install)
    yield
    assert count == 2
