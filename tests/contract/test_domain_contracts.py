import fnmatch
import json
from copy import deepcopy
from itertools import product
from pathlib import Path

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from eaief.cli import main
from eaief.kernel.errors import IllegalTransition, InvalidValue
from eaief.model import (
    EVENTS,
    MACHINES,
    ApprovalState,
    Event,
    ExecutionState,
    KnowledgeState,
    SourceState,
    TaskState,
    Value,
    builtin_types,
    transition,
)
from eaief.model.contracts import (
    BUNDLE,
    CATALOGUE,
    compatibility,
    drift,
    generated_files,
    read_bundle,
)

ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "contracts" / "v2"
V3 = ROOT / "contracts" / "v3"
pytestmark = pytest.mark.contract


def read(path):
    return json.loads(path.read_bytes())


@pytest.mark.ac("WP02-A2")
@pytest.mark.case("state-cartesian-product")
@pytest.mark.parametrize(
    ("aggregate", "enum", "terminals"),
    [
        ("task", TaskState, {"archived"}),
        (
            "execution",
            ExecutionState,
            {"verified", "compensated", "cancelled_before_submit", "failed_pre_submit"},
        ),
        ("knowledge", KnowledgeState, {"rejected", "revoked"}),
        ("source", SourceState, {"revoked"}),
        ("approval", ApprovalState, {"consumed", "expired", "revoked", "rejected"}),
    ],
)
def test_exhaustive_state_product_and_terminal_states(aggregate, enum, terminals):
    legacy = read(V2 / "state_machines.json")
    machine = MACHINES[aggregate]
    states = {state.value for state in enum}
    assert states == set(machine.edges)
    if aggregate in legacy:
        original = legacy[aggregate]
        assert original["initial"] == machine.initial
        assert {k: list(v) for k, v in machine.edges.items()} == original["transitions"]
    assert {state for state, targets in machine.edges.items() if not targets} == terminals
    assert machine.initial in states and all(
        set(targets) <= states for targets in machine.edges.values()
    )
    for old, new in product(states, repeat=2):
        if new in machine.edges[old]:
            assert transition(aggregate, old, new) == new
        else:
            with pytest.raises(IllegalTransition) as error:
                transition(aggregate, old, new)
            assert error.value.problem_details()["type"] == "urn:eaief:problem:illegal-transition"
    for machine_name, old, new in [
        (aggregate, "undeclared", machine.initial),
        (aggregate, machine.initial, "undeclared"),
        ("unregistered", machine.initial, machine.initial),
    ]:
        with pytest.raises(IllegalTransition):
            transition(machine_name, old, new)


def test_catalogue_is_bijective_over_edges_and_each_event_schema_checks_its_envelope(revisions):
    envelope = revisions("evt")
    catalog = read(V3 / CATALOGUE)["events"]
    bundle = read(V3 / BUNDLE)
    edges = {
        (aggregate, old, new)
        for aggregate, machine in MACHINES.items()
        for old, targets in machine.edges.items()
        for new in targets
    }
    assert set(catalog) == set(EVENTS)
    assert len(set(catalog.values())) == len(catalog)
    assert {
        (s.aggregate, s.previous, s.current) for s in EVENTS.values() if s.previous is not None
    } == edges
    prefixes = {
        "task": "tsk",
        "execution": "exe",
        "knowledge": "knw",
        "approval": "apr",
        "source": "src",
        "information": "obj",
        "conflict": "cnf",
        "requirement": "rqt",
        "gap": "gap",
        "gate": "suf",
        "context": "ctx",
        "model": "obs",
        "plan": "pln",
        "policy": "pol",
        "receipt": "rcp",
        "validation": "val",
        "budget": "bdg",
        "handoff": "hnd",
        "result": "dlv",
        "audit": "aud",
    }
    for event_type, location in catalog.items():
        spec = EVENTS[event_type]
        subject = revisions(prefixes[spec.aggregate])["id"]
        data = (
            dict(kind="transition", previous=spec.previous, current=spec.current, reason="reviewed")
            if spec.previous
            else dict(
                kind="revision",
                record={
                    "id": subject,
                    "kind": "other_registered",
                    "tenant": envelope["tenant"],
                    "revision": 1,
                },
                evidence=[],
                reason="recorded",
            )
        )
        raw = envelope | dict(
            type=event_type,
            source="urn:example:catalogue",
            subject=subject,
            time=envelope["created_at"],
            data=data,
        )
        published = json.loads(Event.model_validate_json(json.dumps(raw)).model_dump_json())
        assert published["createdat"] == published["time"] and "created_at" not in published
        assert all(key.isalnum() and key.islower() for key in published)
        name, fragment = location.split("#")
        assert name == BUNDLE
        validator = Draft202012Validator({**bundle, "$ref": "#" + fragment})
        validator.validate(published)
        assert not validator.is_valid(published | {"type": "eaief.unregistered.changed.v1"})
        if spec.previous:
            assert not validator.is_valid(published | {"data": data | {"current": spec.previous}})


def test_event_type_subject_and_transition_must_agree(revisions):
    base = revisions("evt")
    data = dict(kind="transition", previous="received", current="scoped", reason="ready")
    event = base | dict(
        type="eaief.task.received_to_scoped.v1",
        source="/tasks",
        subject=revisions("tsk")["id"],
        time=base["created_at"],
        data=data,
    )
    assert Event.model_validate_json(json.dumps(event))
    changed = [
        {"specversion": "0.3"},
        {"source": "bad uri"},
        {"source": "http://[broken"},
        {"source": "%xx"},
        {"type": "eaief.task.missing.v1"},
        {"subject": revisions("src")["id"]},
        {"data": data | {"current": "cancelled"}},
        {"data": data | {"current": "archived"}},
        {"data": data | {"kind": "unknown"}},
    ]
    notice = dict(
        kind="revision",
        record=dict(kind="task", id=event["subject"], revision=1, tenant=base["tenant"]),
        evidence=[],
        reason="created",
    )
    normal_notice = event | {"data": notice, "type": "eaief.task.received.v1"}
    assert Event.model_validate_json(json.dumps(normal_notice))
    changed.append({"data": notice})
    for patch in changed:
        with pytest.raises((InvalidValue, IllegalTransition)):
            Event.model_validate_json(json.dumps(event | patch))
    for patch in ({"data": data}, {"subject": revisions("tsk")["id"]}, {"tenant": "different"}):
        with pytest.raises(InvalidValue):
            Event.model_validate_json(json.dumps(normal_notice | patch))


@pytest.mark.ac("WP02-A3")
@pytest.mark.case("contract-byte-drift")
def test_generated_contracts_match_checkout_and_changed_model_drifts(tmp_path):
    assert drift(V3) == ()
    original = {name: (V3 / name).read_bytes() for name in (BUNDLE, CATALOGUE)}
    assert original == generated_files()
    for name, contents in original.items():
        assert b"\r" not in contents and contents.endswith(b"\n")
        (tmp_path / name).write_bytes(contents)

    class AdditionalObservation(Value):
        label: str

    from eaief.model import CONTRACT_MODELS

    assert drift(tmp_path, (*CONTRACT_MODELS, AdditionalObservation)) == (BUNDLE,)
    (tmp_path / CATALOGUE).unlink()
    assert drift(tmp_path) == (CATALOGUE,)
    assert original == {name: (V3 / name).read_bytes() for name in original}


@pytest.mark.ac("WP02-A3")
@pytest.mark.case("compatibility-controls")
def test_required_field_removal_and_optional_addition_are_classified():
    before = {
        "$defs": {
            "Record": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            }
        }
    }
    removed = deepcopy(before)
    del removed["$defs"]["Record"]["properties"]["name"]
    assert compatibility(before, removed) == "breaking"
    removed["$defs"]["Record"].pop("required")
    assert compatibility(before, removed) == "breaking"
    added = deepcopy(before)
    added["$defs"]["Record"]["properties"]["extra"] = {"type": "integer"}
    assert compatibility(before, added) == "compatible"
    added["$defs"]["Record"]["required"].append("extra")
    assert compatibility(before, added) == "breaking"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ({"type": "string"}, {"type": "number"}, "breaking"),
        ({"enum": ["a"]}, {"enum": ["b", "a"]}, "compatible"),
        ({"enum": [True]}, {"enum": [1]}, "breaking"),
        (
            {"oneOf": [{"type": "number"}]},
            {"oneOf": [{"type": "number"}, {"type": "integer"}]},
            "breaking",
        ),
        (
            {"properties": {"nested": {"items": {"type": "integer"}}}},
            {"properties": {"nested": {"items": {"type": "string"}}}},
            "breaking",
        ),
        ({"additionalProperties": False}, {"additionalProperties": True}, "compatible"),
        ({"additionalProperties": True}, {"additionalProperties": False}, "breaking"),
        ({"const": None}, {}, "breaking"),
        ({"minimum": 1}, {"minimum": 2}, "breaking"),
        ({"description": "old"}, {"description": "new"}, "compatible"),
    ],
)
def test_compatibility_checks_nested_shapes_and_fails_closed(before, after, expected):
    assert compatibility(before, after) == expected


@pytest.mark.ac("WP02-A4")
@pytest.mark.case("v2-contract-inventory")
def test_mapping_covers_frozen_definitions_events_and_operations_and_resolves_targets():
    doc = (V3 / "MAPPING.md").read_text(encoding="utf-8")
    bundle = read(V3 / BUNDLE)["$defs"]
    catalogue = read(V3 / CATALOGUE)["events"]
    sections = {
        "Definitions": set(read(V2 / "eaief.v2.schema.json")["$defs"]),
        "Events": {e["type"] for e in read(V2 / "event_catalog.json")["events"]},
        "Operations": {
            op["operationId"]
            for path in read(V2 / "openapi.v2.json")["paths"].values()
            for op in path.values()
            if isinstance(op, dict) and "operationId" in op
        },
    }
    for section, original in sections.items():
        table = doc.split(f"## {section}\n", 1)[1].split("\n## ", 1)[0]
        rows = [
            tuple(cell.strip().strip("`") for cell in line.strip("|").split("|"))
            for line in table.splitlines()
            if line.startswith("| `")
        ]
        assert len(rows) == len(original) and {row[0] for row in rows} == original
        for _, target, reason in rows:
            assert reason.strip()
            if target == "removed":
                assert len(reason.split()) >= 4
            elif section == "Events":
                assert fnmatch.filter(catalogue, target), target
            elif target == "kernel.errors.ProblemDetails":
                from eaief.kernel.errors import ProblemDetails

                assert "type" in ProblemDetails.__required_keys__
            else:
                assert target in bundle, target


def test_shipped_payload_data_matches_every_registered_v2_schema_and_dependencies():
    original = read(V2 / "eaief.v2.schema.json")["$defs"]
    index = {
        r["type_id"]: r["payload_schema"].split("/")[-1] for r in read(V2 / "type_registry.json")
    }
    assert set(index.values()) == {name for name in original if name.startswith("Payload_")}
    packaged = dict(builtin_types())
    assert set(index) == set(packaged)

    def references(document):
        if isinstance(document, dict):
            for k, value in document.items():
                if k == "$ref":
                    yield value.removeprefix("#/$defs/")
                else:
                    yield from references(value)
        elif isinstance(document, list):
            for item in document:
                yield from references(item)

    for key, wire_name in index.items():
        schema = packaged[key].unpack()
        dependencies = {}
        pending = list(references(original[wire_name]))
        while pending:
            name = pending.pop()
            if name not in dependencies:
                dependencies[name] = original[name]
                pending.extend(references(original[name]))
        assert schema.pop("$defs", {}) == dependencies
        assert schema == original[wire_name]
        Draft202012Validator.check_schema(packaged[key].unpack())


@pytest.fixture
def exported_cli_contracts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(main, ["contracts", "export"])
    assert result.exit_code == 0, result.output
    return runner, Path("contracts/v3")


def test_contract_cli_exports_independently_and_compares_files(exported_cli_contracts):
    runner, out = exported_cli_contracts
    assert drift(out) == ()
    same = runner.invoke(main, ["contracts", "compare", str(V3 / BUNDLE), str(out / BUNDLE)])
    assert same.exit_code == 0 and same.output.strip() == "compatible"
    out_file = out / "ordinary-file"
    out_file.touch()
    assert (
        runner.invoke(main, ["contracts", "export", "--output", str(out_file / "child")]).exit_code
        != 0
    )


def test_contract_cli_reports_a_removed_property_as_breaking(exported_cli_contracts):
    runner, out = exported_cli_contracts
    candidate = read(out / BUNDLE)
    del candidate["$defs"]["Task"]["properties"]["state"]
    (out / BUNDLE).write_text(json.dumps(candidate), encoding="utf-8")
    bad = runner.invoke(main, ["contracts", "compare", str(V3 / BUNDLE), str(out / BUNDLE)])
    assert bad.exit_code == 1 and bad.output.strip() == "breaking"


@pytest.mark.parametrize(
    "raw",
    (b"{}", b"!", b"\xff", b'{"$defs":{"Bad":{"type":"unknown"}}}'),
    ids=("missing-definitions", "invalid-json", "invalid-bytes", "invalid-schema"),
)
def test_contract_cli_refuses_each_malformed_candidate(tmp_path, raw):
    candidate = tmp_path / BUNDLE
    candidate.write_bytes(raw)
    with pytest.raises(InvalidValue):
        read_bundle(candidate)
    result = CliRunner().invoke(main, ["contracts", "compare", str(V3 / BUNDLE), str(candidate)])
    assert result.exit_code == 1


def test_released_contract_gate_requires_version_bump_for_breaking_change(tmp_path, capsys):
    import runpy
    import subprocess

    gate = runpy.run_path(str(ROOT / "tools" / "check_contract_release.py"))["main"]

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("commit", "--allow-empty", "-m", "Initial")
    git("tag", "archive")
    git("tag", "v2.0.0")
    path = tmp_path / "contracts" / "v3" / BUNDLE
    path.parent.mkdir(parents=True)
    record = {
        "type": "object",
        "properties": {"message": {"type": "string"}},
        "required": ["message"],
    }
    base = {"x-contract-version": 3, "$defs": {"Record": record}}
    path.write_text(json.dumps(base), encoding="utf-8")
    assert gate(tmp_path) == 0
    git("add", "contracts")
    git("commit", "-m", "Contract")
    git("tag", "v3.0.0")
    git("tag", "v4.0.0rc1")
    assert gate(tmp_path) == 0
    record["properties"]["note"] = {"type": "string"}
    path.write_text(json.dumps(base), encoding="utf-8")
    assert gate(tmp_path) == 0
    del record["properties"]["message"]
    del record["required"]
    path.write_text(json.dumps(base), encoding="utf-8")
    assert gate(tmp_path) == 1
    path.write_text(json.dumps(base | {"x-contract-version": 4}), encoding="utf-8")
    assert gate(tmp_path) == 0
    path.write_text(json.dumps(base | {"x-contract-version": 2}), encoding="utf-8")
    assert gate(tmp_path) == 1
    assert "v3.0.0: breaking" in capsys.readouterr().out


def test_export_is_independent_of_location_hash_seed_and_timezone(tmp_path):
    import os
    import subprocess
    import sys

    for index, zone in enumerate(("UTC", "Pacific/Auckland")):
        directory = tmp_path / str(index)
        directory.mkdir()
        subprocess.run(
            [sys.executable, "-c", "from eaief.cli import main; main()", "contracts", "export"],
            env={**os.environ, "TZ": zone, "PYTHONHASHSEED": str(index + 1)},
            cwd=directory,
            check=True,
        )
        for name in (BUNDLE, CATALOGUE):
            assert (directory / "contracts" / "v3" / name).read_bytes() == (V3 / name).read_bytes()


def test_source_validation_can_finish_atomically_or_after_a_pending_check():
    assert transition("source", "registered", "validated") == "validated"
    assert transition("source", "registered", "validating") == "validating"
    assert transition("source", "validating", "validated") == "validated"
    assert transition("source", "validated", "active") == "active"
    with pytest.raises(IllegalTransition):
        transition("source", "registered", "active")


def payload_witness(schema, definitions):
    if "$ref" in schema:
        return payload_witness(definitions[schema["$ref"].split("/")[-1]], definitions)
    if "oneOf" in schema:
        return payload_witness(schema["oneOf"][0], definitions)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = kind[0]
    if kind == "object":
        return {
            key: payload_witness(schema["properties"][key], definitions)
            for key in schema.get("required", [])
        }
    if kind == "array":
        return [
            payload_witness(schema["items"], definitions) for _ in range(schema.get("minItems", 0))
        ]
    if kind in {"integer", "number"}:
        return max(1, schema.get("minimum", 0))
    return {"boolean": True, "null": None, "string": "sample"}[kind]


@pytest.mark.parametrize(
    "type_id",
    sorted(read(V2 / "type_registry.json"), key=lambda entry: entry["type_id"]),
    ids=lambda entry: entry["type_id"],
)
def test_each_builtin_accepts_a_witness_and_rejects_a_missing_required_field(type_id):
    from eaief.model import JsonObject, PayloadRegistry

    definitions = read(V2 / "eaief.v2.schema.json")["$defs"]
    schema = definitions[type_id["payload_schema"].split("/")[-1]]
    positive = payload_witness(schema, definitions)
    registry = PayloadRegistry()
    registry.validate("workshop", type_id["type_id"], 1, JsonObject(positive))
    del positive[schema["required"][0]]
    with pytest.raises(InvalidValue, match="does not satisfy"):
        registry.validate("workshop", type_id["type_id"], 1, JsonObject(positive))


@pytest.mark.parametrize("with_existing", [False, True])
def test_export_restores_previous_pair_after_failed_replace_and_retry(
    tmp_path, monkeypatch, with_existing
):
    from eaief.model.contracts import export_contracts

    before = (
        {BUNDLE: b"previous bundle\n", CATALOGUE: b"previous catalogue\n"} if with_existing else {}
    )
    for name, value in before.items():
        (tmp_path / name).write_bytes(value)
    replace = Path.replace

    def fail_catalogue(path, target):
        if path.name == CATALOGUE:
            raise OSError("simulated disk error")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_catalogue)
        with pytest.raises(OSError, match="simulated disk error"):
            export_contracts(tmp_path)
    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == before
    export_contracts(tmp_path)
    assert drift(tmp_path) == ()
