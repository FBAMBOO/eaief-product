import importlib
import sys

import pytest

from eaief.kernel.errors import InvalidPlugin
from eaief.kernel.plugins import discover_plugins

pytestmark = pytest.mark.unit


@pytest.fixture
def install(tmp_path, monkeypatch):
    """Publish real dist-info metadata on a temporary import path without an index or build."""
    monkeypatch.syspath_prepend(str(tmp_path))
    module = "foundation_test_plugin"
    monkeypatch.delitem(sys.modules, module, raising=False)

    def publish(
        *, group="eaief.sources", name="sample", changes=None, duplicate=False, target="make"
    ):
        manifest = {
            "name": name,
            "version": "1.2.0",
            "port": "SourceConnector",
            "capabilities": ["read"],
            "configuration_schema": {"type": "object", "properties": {"label": {"type": "string"}}},
        }
        manifest.update(changes or {})
        (tmp_path / f"{module}.py").write_text(
            "def make(config):\n    return config['label']\n"
            f"make.manifest = {manifest!r}\n"
            "class NotCallable:\n    pass\nconstant = NotCallable()\nconstant.manifest = make.manifest\n",
            encoding="utf-8",
        )
        for dist in (
            ("foundation_sample", "foundation_duplicate") if duplicate else ("foundation_sample",)
        ):
            info = tmp_path / f"{dist}-1.0.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(
                f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.0\n", encoding="utf-8"
            )
            (info / "entry_points.txt").write_text(
                f"[{group}]\n{name} = {module}:{target}\n", encoding="utf-8"
            )
        importlib.invalidate_caches()

    return publish


@pytest.mark.parametrize(
    ("group", "port"),
    [
        ("sources", "SourceConnector"),
        ("models", "ModelProvider"),
        ("embedders", "Embedder"),
        ("policy", "PolicyEngine"),
        ("tools", "Tool"),
        ("workflow", "WorkflowEngine"),
        ("verifiers", "ClaimVerifier"),
        ("parsers", "Parser"),
        ("secrets", "SecretProvider"),
        ("telemetry", "Telemetry"),
    ],
)
def test_discovery_uses_installed_entry_point_metadata(install, group, port):
    install(group=f"eaief.{group}", changes={"port": port})
    registered = discover_plugins(f"eaief.{group}")["sample"]
    assert registered.manifest.port == port
    assert registered.manifest.capabilities == ("read",)
    assert registered.factory({"label": "supported"}) == "supported"


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "different"},
        {"name": ""},
        {"version": "broken"},
        {"port": "Tool"},
        {"capabilities": ["read", "read"]},
        {"capabilities": [" "]},
        {"extra_key": True},
        {"configuration_schema": {"type": "imaginary"}},
        {"configuration_schema": []},
        {"configuration_schema": {"$schema": "urn:unsupported"}},
    ],
)
def test_invalid_manifest_withholds_registration(install, changes):
    install(changes=changes)
    with pytest.raises(InvalidPlugin):
        discover_plugins("eaief.sources")


@pytest.mark.parametrize("target", ["missing", "constant"])
def test_invalid_entry_point(install, target):
    install(target=target)
    with pytest.raises(InvalidPlugin):
        discover_plugins("eaief.sources")


def test_duplicate_name_and_unknown_group(install):
    install(duplicate=True)
    with pytest.raises(InvalidPlugin, match="Duplicate"):
        discover_plugins("eaief.sources")
    with pytest.raises(InvalidPlugin, match="Unknown"):
        discover_plugins("eaief.unknown")


@pytest.mark.parametrize("schema", [True, False])
def test_valid_boolean_configuration_schema(install, schema):
    install(changes={"configuration_schema": schema})
    assert discover_plugins("eaief.sources")["sample"].manifest.configuration_schema is schema


def test_plugin_import_failure_is_a_public_problem(install, tmp_path):
    install()
    (tmp_path / "foundation_test_plugin.py").write_text(
        "raise RuntimeError('internal sample message')", encoding="utf-8"
    )
    with pytest.raises(InvalidPlugin) as caught:
        discover_plugins("eaief.sources")
    assert "internal sample message" not in str(caught.value.problem_details())
