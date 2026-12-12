"""The core wheel can discover all four factories without importing the optional SDK."""

import os
from importlib.util import find_spec

import pytest

from eaief.adapters.tools import mcp
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from tests.unit.test_governed_action_validation import descriptor, samples

pytestmark = pytest.mark.contract
__all__ = ["samples"]


def test_core_tool_manifests_and_missing_extra(monkeypatch, samples):
    if os.getenv("EAIEF_TEST_REQUIRE_CORE_ONLY") == "1":
        assert find_spec("mcp") is None

    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(mcp, "import_module", missing)
    plugins = discover_plugins("eaief.tools")
    assert {"python", "sql", "http", "mcp"} <= plugins.keys()
    for name in ("python", "sql", "http", "mcp"):
        item = plugins[name]
        assert item.manifest.port == "Tool" and item.manifest.name == name
        with pytest.raises(ConfigurationError):
            item.factory({})
    with pytest.raises(ConfigurationError, match="extra"):
        mcp.MCPTool(
            descriptor=descriptor(samples),
            connect=missing,
            names={"submit": "local"},
            byte_limit=50,
            page_limit=1,
        )


def test_callable_names_are_resolved_only_when_installed(samples, monkeypatch):
    from types import SimpleNamespace

    from eaief.adapters.tools import plugins

    async def installed(hand):
        return "Observed"

    found = []

    def registered(*, group, name):
        found.append((group, name))
        return [SimpleNamespace(load=lambda: installed)] if name == "workshop" else []

    monkeypatch.setattr(plugins, "entry_points", registered)
    factory = discover_plugins("eaief.tools")["python"].factory
    config = descriptor(samples).model_dump(mode="json")
    with pytest.raises(ConfigurationError):
        factory({"descriptor": config, "operations": {"submit": "module.attribute"}})
    tool = factory({"descriptor": config, "operations": {"submit": "workshop"}})
    assert tool.operations["submit"] is installed
    assert found == [
        ("eaief.tool_callables", "module.attribute"),
        ("eaief.tool_callables", "workshop"),
    ]


def test_exact_release_licences_keep_other_spellings_under_review():
    import runpy
    from pathlib import Path

    policy = runpy.run_path(str(Path(__file__).parents[2] / "tools/review_dependencies.py"))
    exact = policy["REVIEWED_PERMISSIVE"]
    for name, version, spelling in (("cffi", "2.1.1", "MIT-0"), ("pywin32", "312", "PSF")):
        assert (name, version, spelling) in exact
        assert (name, "other", spelling) not in exact
        assert (name, version, "MPL-2.0") not in exact
        assert not policy["permitted"](spelling)


def test_refuse_unpinned_sql_target_or_missing_fence(samples):
    from sqlalchemy.engine import make_url

    from eaief.adapters.tools.sql import SQLTool, identity

    assert identity(make_url("postgresql+asyncpg:///workshop")) == "workshop"
    for url in ("sqlite+aiosqlite://", "sqlite+aiosqlite:///ledger?mode=ro", "sqlite:///record"):
        with pytest.raises(ConfigurationError):
            identity(make_url(url))
    for sql in ("select :key", "select :fence", "select :key, :fence; select 1"):
        with pytest.raises(ConfigurationError):
            SQLTool(
                descriptor=descriptor(samples),
                store_database="store",
                target_database="target",
                statements={"submit": sql},
            )
