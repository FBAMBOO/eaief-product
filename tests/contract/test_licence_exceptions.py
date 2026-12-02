import io
import json
import runpy
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
GATE = Path(__file__).resolve().parents[2] / "tools/review_dependencies.py"
DECISION = "https://github.com/example/policy/pull/1#issuecomment-1"
APPROVAL = {
    "distribution": "pathspec",
    "licence": "MPL-2.0",
    "scope": "build-development",
    "approved_by": "Architect",
    "decision": DECISION,
    "date": "2026-12-01",
    "reason": "Synthetic build-only dependency.",
}
PUBLIC = '{ registry = "https://pypi.org/simple" }'
ROOT_EDGES = """
dependencies = [{ name = "sample" }]
[package.optional-dependencies]
dev = [{ name = "pathspec" }]
"""


def package(name, edges="", *, version="1.0", source=PUBLIC):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {source}\n{edges}\n'


PATHSPEC = package("pathspec", version="1.1.1")


@pytest.fixture
def gate(tmp_path, monkeypatch, capsys):
    main = runpy.run_path(str(GATE))["main"]
    docs = tmp_path / "docs/development"
    docs.mkdir(parents=True)

    def run(*, edges=ROOT_EDGES, packages=None, entries=(APPROVAL,), metadata=None):
        lock = package("product", edges, source='{ editable = "." }')
        lock += package("sample") + PATHSPEC if packages is None else packages
        (tmp_path / "uv.lock").write_text(lock, encoding="utf-8")
        policy = "".join(
            "[[exception]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in entry.items())
            for entry in entries
        )
        (docs / "licence-exceptions.toml").write_text(policy or "exception = []", encoding="utf-8")

        def read_public_release(url, timeout):
            base = "https://pypi.org/pypi/"
            assert url.startswith(base) and url.endswith("/json")
            name = url.removeprefix(base).split("/")[0]
            # The reviewed pathspec wheel predates the SPDX metadata field.
            expression = None if name == "pathspec" else "MIT"
            document = {"info": {"license_expression": expression}}
            return io.BytesIO(json.dumps((metadata or {}).get(name, document)).encode())

        monkeypatch.setitem(main.__globals__, "urlopen", read_public_release)
        status = main(tmp_path)
        return status, capsys.readouterr(), (docs / "third-party.md").read_text(encoding="utf-8")

    return run


def test_build_exception_retains_observed_licence_and_links_one_decision(gate):
    status, log, inventory = gate()
    assert status == 0 and log.err == ""
    assert log.out.splitlines() == [
        f"Applied licence exception: pathspec, MPL-2.0, build-development — {DECISION}",
        "Wrote 2 locked dependencies to docs/development/third-party.md.",
    ]
    assert f"| MPL-2.0 | Build / development | [Architect decision]({DECISION}) |" in inventory


def test_permissive_shipped_release_passes_without_an_exception(gate):
    status, log, inventory = gate(
        edges='dependencies = [{ name = "sample" }]', packages=package("sample"), entries=()
    )
    assert status == 0 and log.err == ""
    assert "Applied" not in log.out and "| MIT | Shipped | — |" in inventory


def test_original_unapproved_mpl_release_is_withheld(gate):
    status, log, inventory = gate(entries=())
    assert status == 1 and "pathspec 1.1.1: MPL-2.0 requires licence review" in log.err
    assert "| MPL-2.0 | Build / development | — |" in inventory


@pytest.mark.parametrize("expression", ["MIT", "GPL-3.0-only", "MPL-2.0 OR MIT"])
def test_changed_expression_invalidates_exception(gate, expression):
    status, log, inventory = gate(
        metadata={"pathspec": {"info": {"license_expression": expression}}}
    )
    assert status == 1 and "Unused licence exception: pathspec" in log.err
    assert f"| {expression} | Build / development | — |" in inventory and DECISION not in inventory


@pytest.mark.parametrize(
    "edges",
    [
        'dependencies = [{ name = "adapter", extra = ["parser"] }]',
        '[package.optional-dependencies]\nserver = [{ name = "adapter", extra = ["parser"] }]',
        '[package.optional-dependencies]\npostgres = [{ name = "adapter", extra = ["parser"] }]\ndev = [{ name = "pathspec" }]',
    ],
)
def test_transitive_shipped_dependency_lapses_build_approval(gate, edges):
    optional = '[package.optional-dependencies]\nparser = [{ name = "pathspec" }]'
    status, log, inventory = gate(edges=edges, packages=package("adapter", optional) + PATHSPEC)
    assert status == 1 and "MPL-2.0 requires licence review (Shipped)" in log.err
    assert "| MPL-2.0 | Shipped | — |" in inventory and "Applied" not in log.out


def test_unselected_transitive_extra_is_not_shipped(gate):
    edges = 'dependencies = [{ name = "adapter" }]\n[package.optional-dependencies]\ndev = [{ name = "pathspec" }]'
    optional = '[package.optional-dependencies]\nparser = [{ name = "pathspec" }]'
    status, _, inventory = gate(edges=edges, packages=package("adapter", optional) + PATHSPEC)
    assert status == 0 and "| MPL-2.0 | Build / development | [Architect decision]" in inventory


def test_shipped_branch_of_a_forked_lock_is_traversed(gate):
    edges = f'dependencies = [{{ name = "adapter", version = "1.0", source = {PUBLIC} }}]'
    packages = (
        package("adapter", 'dependencies = [{ name = "pathspec" }]')
        + package("adapter", version="2.0")
        + PATHSPEC
    )
    status, _, inventory = gate(edges=edges, packages=packages)
    assert status == 1 and "| MPL-2.0 | Shipped | — |" in inventory
    status, _, inventory = gate(
        edges=edges.replace('version = "1.0"', 'version = "2.0"'), packages=packages
    )
    assert status == 0 and "| MPL-2.0 | Build / development | [Architect decision]" in inventory


def test_other_mpl_distribution_is_withheld_even_when_approval_is_used(gate):
    status, log, inventory = gate(
        edges='[package.optional-dependencies]\ndev = [{ name = "sample" }, { name = "pathspec" }]',
        metadata={"sample": {"info": {"license_expression": "MPL-2.0"}}},
    )
    assert status == 1 and "sample 1.0: MPL-2.0 requires licence review" in log.err
    assert "| MPL-2.0 | Build / development | — |" in inventory and DECISION in inventory


def test_exception_for_absent_release_fails_an_otherwise_permissive_lock(gate):
    status, log, inventory = gate(
        edges='dependencies = [{ name = "sample" }]', packages=package("sample")
    )
    assert status == 1 and "Unused licence exception: pathspec" in log.err
    assert DECISION not in inventory and "Applied" not in log.out


@pytest.mark.parametrize("field", APPROVAL)
def test_missing_exception_field_withholds_approval(gate, field):
    entry = {k: v for k, v in APPROVAL.items() if k != field}
    status, log, inventory = gate(entries=[entry])
    assert status == 1 and f"missing fields ['{field}']" in log.err
    assert DECISION not in inventory


def test_unknown_exception_field_withholds_approval(gate):
    status, log, inventory = gate(entries=[{**APPROVAL, "wildcard": "*"}])
    assert status == 1 and "unknown fields ['wildcard']" in log.err
    assert DECISION not in inventory


@pytest.mark.parametrize(
    "changes",
    [
        {"scope": "*"},
        {"approved_by": "someone"},
        {"decision": "unrecorded"},
        {"date": "yesterday"},
        {"reason": ""},
    ],
)
def test_invalid_approval_metadata_fails_closed(gate, changes):
    status, log, inventory = gate(entries=[{**APPROVAL, **changes}])
    assert status == 1 and "licence-exceptions.toml" in log.err
    assert DECISION not in inventory


def test_local_copy_cannot_use_public_release_approval(gate):
    local = package("pathspec", version="1.1.1", source='{ directory = "copy" }')
    status, log, inventory = gate(packages=package("sample") + local)
    assert status == 1 and "Unreviewed source" in log.err and DECISION not in inventory


def test_exception_cannot_suppress_an_advisory(gate):
    status, log, inventory = gate(
        metadata={"pathspec": {"info": {}, "vulnerabilities": [{"id": "example"}]}}
    )
    assert status == 1 and "pathspec 1.1.1: open advisory example" in log.err
    assert DECISION in inventory


@pytest.mark.parametrize(
    ("expression", "allowed"),
    [
        ("MIT AND PSF-2.0", True),
        ("MIT AND GPL-3.0-only", False),
        ("GPL-3.0-only AND MIT", False),
        ("Python-2.0", True),
        ("Python-2.0 AND Unclassified", False),
        ("Python-2.0+", False),
    ],
)
def test_shipped_licence_requires_every_conjunct(gate, expression, allowed):
    status, log, inventory = gate(metadata={"sample": {"info": {"license_expression": expression}}})
    assert status == int(not allowed)
    assert f"| {expression} | Shipped | — |" in inventory
    assert ("requires licence review" in log.err) != allowed
