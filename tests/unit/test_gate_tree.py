"""Guard setup and the disk exceptions independently of the runner's mount privileges."""

import ast
import os
import sqlite3
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
SPEC = spec_from_file_location("gate_tree", ROOT / ".github/actions/gate-tree/gate_tree.py")
tree = module_from_spec(SPEC)
SPEC.loader.exec_module(tree)


def test_gate_rejects_an_ordinary_directory_before_creating_a_base(tmp_path, monkeypatch):
    (tmp_path / "memory").mkdir()
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    with pytest.raises(pytest.UsageError, match="Missing private pytest tmpfs"):
        tree.pytest_sessionstart(SimpleNamespace(config=SimpleNamespace()))


def test_unverified_worker_loss_cannot_look_like_an_empty_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    node = SimpleNamespace(gateway=SimpleNamespace(id="gw1"))
    with pytest.raises(pytest.UsageError, match="gw1 failed pytest tmpfs setup"):
        tree.pytest_testnodedown(node, "wrong filesystem")
    (tmp_path / "gw1").write_text("verified", encoding="utf-8")
    # Leave a post-start failure to xdist's normal crash reporting.
    tree.pytest_testnodedown(node, "worker crashed")


def test_disk_selection_is_independent_of_store_and_parameters():
    on_disk = tree._disk_case
    for name in ("blob_durability", "blob_provisioning", "blob_publication", "blobs"):
        assert on_disk(f"tests/integration/test_storage_{name}.py::test_put[asyncio]")
    assert on_disk("tests/security/test_source_hardlinks.py::test_link[asyncio-postgres]")
    assert on_disk(
        "tests/unit/test_tool_boundaries.py::test_sql_target_cannot_alias_store[asyncio]"
    )
    assert on_disk(
        "tests/security/test_source_boundaries.py::test_filesystem_only_returns_regular_confined_files[asyncio-sqlite-default]"
    )
    assert on_disk(
        "tests/contract/test_secret_providers.py::test_file_provider_rejects_directory_invalid_utf8_and_escape"
    )
    assert not on_disk("tests/unit/test_tool_boundaries.py::test_other[asyncio]")
    assert not on_disk("tests/integration/test_workflow_recovery.py::test_recovery[asyncio-sqlite]")


def test_disk_targets_exist():
    for module in tree._BLOBS | {"tests/security/test_source_hardlinks.py"}:
        assert (ROOT / module).is_file(), module
    for target in tree._LINKS:
        module, name = target.split("::")
        source = (ROOT / module).read_text(encoding="utf-8")
        functions = {
            node.name
            for node in ast.parse(source).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert name in functions, target


@pytest.fixture
def worker(tmp_path, monkeypatch):
    mount = tmp_path / "memory"
    mount.mkdir()
    base = mount / "gw0"
    base.mkdir()
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    monkeypatch.setenv("PYTEST_PLUGINS", "gate_tree")
    monkeypatch.setattr(Path, "is_mount", lambda path: path == mount)
    monkeypatch.setattr(tree, "_filesystem", lambda path: "tmpfs")
    config = SimpleNamespace(
        option=SimpleNamespace(basetemp=None),
        workerinput={"workerid": "gw0"},
        _tmp_path_factory=SimpleNamespace(getbasetemp=lambda: base),
    )
    return SimpleNamespace(config=config)


def test_mount_must_be_tmpfs(worker, monkeypatch):
    monkeypatch.setattr(tree, "_filesystem", lambda path: "ext4")
    with pytest.raises(pytest.UsageError, match="Missing private pytest tmpfs"):
        tree.pytest_sessionstart(worker)


def test_filesystem_reports_the_type_found_for_the_target(tmp_path, monkeypatch):
    def findmnt(command, *, text):
        assert command == ["findmnt", "-n", "-o", "FSTYPE", "--target", tmp_path]
        assert text
        return "ext4\n"

    monkeypatch.setattr(tree.subprocess, "check_output", findmnt)
    assert tree._filesystem(tmp_path) == "ext4"


def test_session_checks_placement_before_ordinary_start_hooks(worker, tmp_path):
    observed = []

    def pytest_sessionstart(session):
        observed.append((tmp_path / "gw0").is_file())

    manager = pytest.PytestPluginManager()
    manager.register(tree)
    # A later registration would run first at equal priority.
    manager.register(SimpleNamespace(pytest_sessionstart=pytest_sessionstart))
    manager.hook.pytest_sessionstart(session=worker)
    assert observed == [True]


def test_outside_basetemp_rejected_before_pytest_can_remove_it(worker, tmp_path):
    worker.config.option.basetemp = tmp_path / "outside"
    worker.config._tmp_path_factory.getbasetemp = lambda: pytest.fail("base already requested")
    with pytest.raises(pytest.UsageError, match=r"gw0 pytest base .* is outside"):
        tree.pytest_sessionstart(worker)


def test_basetemp_link_outside_the_mount_is_rejected_before_setup(worker, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "memory" / "link"
    link.symlink_to(outside, target_is_directory=True)
    worker.config.option.basetemp = link / "base"
    worker.config._tmp_path_factory.getbasetemp = lambda: pytest.fail("base already requested")
    with pytest.raises(pytest.UsageError, match=r"gw0 pytest base .* is outside"):
        tree.pytest_sessionstart(worker)


@pytest.mark.parametrize("fault", ["outside", "type", "device"])
def test_worker_must_use_the_private_mount(worker, tmp_path, monkeypatch, fault):
    mount = tmp_path / "memory"
    if fault == "outside":
        worker.config._tmp_path_factory.getbasetemp = lambda: tmp_path
    elif fault == "type":
        monkeypatch.setattr(tree, "_filesystem", lambda path: "tmpfs" if path == mount else "ext4")
    else:
        base = SimpleNamespace(
            parents=(mount,), stat=lambda: SimpleNamespace(st_dev=mount.stat().st_dev + 1)
        )
        worker.config._tmp_path_factory.getbasetemp = lambda: base
    with pytest.raises(pytest.UsageError, match=r"gw0 pytest base .* is off the private tmpfs"):
        tree.pytest_sessionstart(worker)


def test_worker_records_and_reports_its_base_without_exporting_plugin(worker, tmp_path):
    lines = []
    reporter = SimpleNamespace(write_line=lines.append)
    worker.config.pluginmanager = SimpleNamespace(getplugin=lambda name: reporter)
    node = SimpleNamespace(config=worker.config, gateway=SimpleNamespace(id="gw0"))
    with pytest.raises(pytest.UsageError, match="gw0 did not verify"):
        tree.pytest_testnodeready(node)
    base = tmp_path / "memory" / "gw0"
    worker.config.option.basetemp = base
    tree.pytest_sessionstart(worker)
    assert "PYTEST_PLUGINS" not in os.environ
    tree.pytest_testnodeready(node)
    assert lines == [f"gw0 pytest base={base} filesystem=tmpfs SQLite={sqlite3.sqlite_version}"]


@pytest.mark.parametrize("kind", ["ext4", "tmpfs", "ramfs", "same-device"])
def test_disk_fixture_checks_and_records_the_replacement(tmp_path, monkeypatch, kind):
    disk = tmp_path / "disk"
    disk.mkdir()
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    monkeypatch.setattr(tree, "_filesystem", lambda path: "ext4" if kind == "same-device" else kind)
    device = disk.stat().st_dev + (kind != "same-device")
    default = SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=device))
    node = SimpleNamespace(nodeid="tests/unit/test_other.py::test_other", user_properties=[])
    request = SimpleNamespace(node=node)
    fixture = tree.tmp_path.__wrapped__
    assert fixture(request, default) is default
    assert node.user_properties == []
    node.nodeid = "tests/security/test_source_hardlinks.py::test_link[asyncio-postgres]"
    if kind == "ext4":
        path = fixture(request, default)
        assert path.parent == disk and path.is_dir()
        assert node.user_properties == [("durability_filesystem", "ext4")]
    else:
        with pytest.raises(pytest.fail.Exception, match="Durability case requires a disk"):
            fixture(request, default)
        assert node.user_properties == []
