"""Guard setup and the disk exceptions independently of the runner's mount privileges."""

import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit
ACTION = Path(__file__).resolve().parents[2] / ".github/actions/gate-tree"
TREE = runpy.run_path(str(ACTION / "gate_tree.py"))


def test_gate_rejects_an_ordinary_directory_before_creating_a_base(tmp_path, monkeypatch):
    (tmp_path / "memory").mkdir()
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    with pytest.raises(pytest.UsageError, match="Missing private pytest tmpfs"):
        TREE["pytest_sessionstart"](SimpleNamespace(config=SimpleNamespace()))


def test_unverified_worker_loss_cannot_look_like_an_empty_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("EAIEF_GATE_TREE", str(tmp_path))
    node = SimpleNamespace(gateway=SimpleNamespace(id="gw1"))
    with pytest.raises(pytest.UsageError, match="gw1 failed pytest tmpfs setup"):
        TREE["pytest_testnodedown"](node, "wrong filesystem")
    (tmp_path / "gw1").write_text("verified", encoding="utf-8")
    # Leave a post-start failure to xdist's normal crash reporting.
    TREE["pytest_testnodedown"](node, "worker crashed")


def test_disk_selection_is_independent_of_store_and_parameters():
    on_disk = TREE["_disk_case"]
    for name in ("blob_durability", "blob_provisioning", "blob_publication", "blobs"):
        assert on_disk(f"tests/integration/test_storage_{name}.py::test_put[asyncio]")
    assert on_disk("tests/security/test_source_hardlinks.py::test_link[asyncio-postgres]")
    assert on_disk(
        "tests/unit/test_tool_boundaries.py::test_sql_target_cannot_alias_store[asyncio]"
    )
    assert not on_disk("tests/unit/test_tool_boundaries.py::test_other[asyncio]")
    assert not on_disk("tests/integration/test_workflow_recovery.py::test_recovery[asyncio-sqlite]")
