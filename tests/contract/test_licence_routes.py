"""A shipped licence approval must cover every route from the editable project."""

import tomllib
from pathlib import Path

import pytest

from tests.contract.test_licence_exceptions import gate, package

__all__ = ["gate"]
pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
with (ROOT / "docs/development/licence-exceptions.toml").open("rb") as source:
    SHIPPED = {
        item["distribution"]: item
        for item in tomllib.load(source)["exception"]
        if item["scope"] == "shipped"
    }


def exercise(gate, name, route, *, entry=None, expression=None):
    policy = SHIPPED[name] if entry is None else entry
    indirect = '[{ name = "client", extra = ["transport"] }]'
    core = f"dependencies = {indirect}" if route == "core" else "dependencies = []"
    edges = [core, "[package.optional-dependencies]", f"litellm = {indirect}"]
    if route and route != "core":
        edges.append(f"{route} = {indirect}")
    client = package("client", '[package.optional-dependencies]\ntransport = [{ name = "http" }]')
    packages = client + package("http", f'dependencies = [{{ name = "{name}" }}]')
    return gate(
        edges="\n".join(edges),
        packages=packages + package(name, version="2026.11.20" if name == "certifi" else "1.0"),
        entries=[policy],
        metadata={name: {"info": {"license_expression": expression or policy["licence"]}}},
    )


@pytest.mark.parametrize("route", ["core", "server", "dev"])
def test_certifi_rejects_an_extra_path_even_when_a_permitted_path_exists(gate, route):
    status, log, inventory = exercise(gate, "certifi", route)
    assert status == 1 and f"certifi via {route}" in log.err
    assert SHIPPED["certifi"]["decision"] not in inventory
    assert "Applied licence exception" not in log.out


@pytest.mark.parametrize("name", ["tqdm", "regex"])
def test_second_approval_does_not_cover_other_litellm_distributions(gate, name):
    status, log, inventory = exercise(gate, name, "mcp")
    assert status == 1 and f"{name} via mcp" in log.err
    assert SHIPPED[name]["decision"] not in inventory
    status, log, inventory = exercise(gate, name, None)
    assert status == 0 and log.err == "" and SHIPPED[name]["decision"] in inventory


def test_certifi_approval_preserves_both_decision_links(gate):
    status, log, inventory = exercise(gate, "certifi", "mcp")
    assert status == 0 and log.err == ""
    assert "pull/45#issuecomment-7422643267" in inventory
    assert "issues/69#issuecomment-7651946777" in inventory
    assert "MPL-2.0 | Shipped" in inventory


def test_original_decision_alone_does_not_authorise_mcp(gate):
    entry = dict(SHIPPED["certifi"])
    del entry["additional_decision"]
    status, log, inventory = exercise(gate, "certifi", "mcp", entry=entry)
    assert status == 1 and "certifi via mcp" in log.err and entry["decision"] not in inventory
    status, log, inventory = exercise(gate, "certifi", None, entry=entry)
    assert status == 0 and entry["decision"] in inventory


def test_changed_expression_and_invalid_second_decision_are_withheld(gate):
    entry = SHIPPED["certifi"]
    status, log, inventory = exercise(gate, "certifi", "mcp", expression="MIT")
    assert status == 1 and "requires licence review" in log.err
    assert entry["decision"] not in inventory
    for name in ("certifi", "tqdm"):
        altered = SHIPPED[name] | {"additional_decision": "unrecorded"}
        status, log, inventory = exercise(gate, name, "mcp", entry=altered)
        assert status == 1 and "licence-exceptions.toml" in log.err
        assert altered["decision"] not in inventory


def test_optional_extra_cannot_bundle_certifi_as_a_direct_dependency(gate):
    status, log, inventory = gate(
        edges='[package.optional-dependencies]\nmcp = [{ name = "certifi" }]',
        packages=package("certifi", version="2026.11.20"),
        entries=[SHIPPED["certifi"]],
        metadata={"certifi": {"info": {"license_expression": "MPL-2.0"}}},
    )
    assert status == 1 and "transitive" in log.err
    assert SHIPPED["certifi"]["decision"] not in inventory
