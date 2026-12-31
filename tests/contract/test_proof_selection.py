"""Exercise the default collection, its CI partitions and the hosted proof jobs."""

import argparse
import re
import shlex
import subprocess
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from tests.integration.test_catalogue_generated import (
    DEFAULT_SHARDS,
    exercise_examples,
    histories_for,
)

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
HISTORY = "tests/integration/test_catalogue_generated.py::"
# Ruling 153 pins this run-142 prefix independently of the workflow.
CORE_PINNED_ACCEPTANCE = (
    "tests/acceptance/test_s1_verification.py",
    "tests/acceptance/test_retrieval_relevance.py",
    "tests/acceptance/test_context_projection.py",
    "tests/acceptance/test_generated_verification.py",
    "tests/acceptance/test_catalogue_identity.py",
    "tests/acceptance/test_verification_lifecycle.py",
)
# Ruling 166 closes the new parts to these paths, even if a swap preserves the union.
PINNED_INTEGRATION = (
    "tests/integration/test_catalogue_generated.py",
    "tests/integration/test_catalogue_oracle.py",
    "tests/integration/test_type_registry.py",
    "tests/integration/test_entity_candidates.py",
    "tests/integration/test_catalogue_history.py",
    "tests/integration/test_catalogue_governance.py",
    "tests/integration/test_retrieval_sources.py",
    "tests/integration/test_requirement_evidence.py",
    "tests/integration/test_requirement_proposals.py",
    "tests/integration/test_retrieval_maintenance.py",
)
KNOWLEDGE_STORE = (
    "tests/integration/test_knowledge_storage.py",
    "tests/integration/test_knowledge_ordering.py",
)
KNOWLEDGE_USE_A = tuple(
    f"tests/integration/test_knowledge_{name}.py"
    for name in ("context", "derived", "preservation", "reviews", "use", "verification")
)
KNOWLEDGE_USE_B = tuple(
    f"tests/integration/test_knowledge_{name}.py"
    for name in ("deletion", "feedback", "flags", "learning", "notices", "restart", "tasks")
)
KNOWLEDGE_USE = tuple(sorted((*KNOWLEDGE_USE_A, *KNOWLEDGE_USE_B)))
# Linux Core runs knowledge use as one part; PostgreSQL runs it in two (ruling 249.3).
# Ruling 311.2: the S6 suite runs in a part of its own, with the watchdog of a scenario part.
KNOWLEDGE_LIFECYCLE = ("tests/acceptance/test_s6_knowledge.py",)
EXTENDED = ("-o", "faulthandler_timeout=150")
KNOWLEDGE_PARTS = {
    "core-parts": {
        "knowledge-store": KNOWLEDGE_STORE,
        "knowledge-use": KNOWLEDGE_USE,
        "knowledge-lifecycle": KNOWLEDGE_LIFECYCLE + EXTENDED,
    },
    "postgres": {
        "knowledge-lifecycle": KNOWLEDGE_LIFECYCLE + EXTENDED,
        "knowledge-store": KNOWLEDGE_STORE,
        "knowledge-use-a": KNOWLEDGE_USE_A,
        "knowledge-use-b": KNOWLEDGE_USE_B,
    },
}
WORKFLOW_PARTS = {
    "workflow-kit": (
        "tests/contract/test_workflow_engine.py",
        "tests/integration/test_workflow_authority.py",
        "tests/integration/test_workflow_indexes.py",
        "tests/integration/test_workflow_processes.py",
    ),
    "workflow-limits": (
        "tests/integration/test_workflow_limits.py",
        "tests/integration/test_workflow_s1.py",
    ),
    # Ruling 208.4: the task-runtime survey items leave workflow-limits for a part of their own.
    "workflow-runtime": ("tests/integration/test_workflow_runtime.py",),
    "workflow-spans": ("tests/integration/test_workflow_spans.py",),
    "workflow-recovery": ("tests/integration/test_workflow_recovery.py",),
    "workflow-human": (
        "tests/integration/test_workflow_human.py",
        "tests/integration/test_workflow_s2.py",
    ),
    "workflow-actions": ("tests/integration/test_workflow_actions.py",),
    # Ruling 302.3: the resumes after an action leave workflow-actions for a part of their own.
    "workflow-repeats": ("tests/integration/test_workflow_repeats.py",),
    # Ruling 309.4: the cases of rulings 303 and 309 leave workflow-repeats for a part of their own.
    "workflow-effects": ("tests/integration/test_workflow_effects.py",),
    "workflow-ballots": ("tests/integration/test_workflow_ballots.py",),
    "workflow-interruptions": ("tests/integration/test_workflow_interruptions.py",),
    "workflow-reversals": ("tests/integration/test_workflow_reversals.py",),
    # Ruling 204.4: the one part approved in advance by 195.3.7, 196.5 and 197.5.5.
    "workflow-receipts": (
        "tests/integration/test_workflow_ballot_histories.py",
        "tests/integration/test_workflow_clarification_receipts.py",
    ),
    # Ruling 205.3: the review-command items leave workflow-kit for a part of their own.
    "workflow-reviews": ("tests/integration/test_workflow_reviews.py",),
}
SCENARIO_PARTS = {
    "workflow-limits",
    "workflow-runtime",
    "workflow-spans",
    "workflow-recovery",
    "workflow-human",
    "workflow-actions",
    "workflow-repeats",
    "workflow-effects",
    "workflow-ballots",
    "workflow-interruptions",
    "workflow-receipts",
    "workflow-reviews",
}
WORKFLOW_TIMEOUTS = {
    **dict.fromkeys(SCENARIO_PARTS, EXTENDED),
    "workflow-reversals": ("-o", "faulthandler_timeout=300"),  # Rulings 198.5 and 204.5.
}
# The knowledge part is the only one outside the workflow- prefix (311.2).
ITEM_TIMEOUTS = {**WORKFLOW_TIMEOUTS, "knowledge-lifecycle": EXTENDED}
WORKFLOW_SELECTIONS = {
    name: paths + WORKFLOW_TIMEOUTS.get(name, ()) for name, paths in WORKFLOW_PARTS.items()
}
WORKFLOW_CONTRACT, *WORKFLOW_INTEGRATION = (
    path for group in WORKFLOW_PARTS.values() for path in group
)
POSTGRES_ONLY_PINS = (
    "tests/integration/test_enrichment.py",
    "tests/integration/test_requirement_gates.py",
)
GOVERNED_INTEGRATION = (
    "tests/integration/test_mcp_discovery.py",
    "tests/integration/test_execution_observations.py",
    "tests/integration/test_execution_recovery.py",
    "tests/integration/test_execution_preparation.py",
    "tests/integration/test_approval_decisions.py",
    "tests/integration/test_governed_replay.py",
)
PINNED_ACCEPTANCE = (
    "tests/acceptance/test_verification_verifiers.py",
    "tests/acceptance/test_context_lifecycle.py",
    "tests/acceptance/test_verification_delivery.py",
    "tests/acceptance/test_context_planning.py",
    "tests/acceptance/test_context_dependencies.py",
    "tests/acceptance/test_context_witnesses.py",
    "tests/acceptance/test_verification_gap_and_publication.py",
    "tests/acceptance/test_context_calls.py",
)


def ignores(*paths: str) -> list[str]:
    return [f"--ignore={path}" for path in paths]


def collected(*selection: str) -> set[str]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "--no-cov",
            "-q",
            "--color=no",
            *selection,
        ],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    node_ids = [
        line for line in result.stdout.splitlines() if line.startswith("tests/") and "::" in line
    ]
    assert len(node_ids) == len(set(node_ids)), "pytest collected a node ID more than once"
    return set(node_ids)


@pytest.mark.parametrize("family", ["core-parts", "postgres"])
def test_all_workflow_modules_are_explicitly_assigned(family):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    parts = jobs[family]["strategy"]["matrix"]["part"]
    assigned = {
        p["name"]: tuple(shlex.split(p["selection"]))
        for p in parts
        if p["name"].startswith("workflow-")
    }
    assert assigned == WORKFLOW_SELECTIONS
    assert {
        p["name"]: tuple(shlex.split(p["selection"]))
        for p in parts
        if p["name"].startswith("knowledge-")
    } == KNOWLEDGE_PARTS[family]
    knowledge = {
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "tests/integration").glob("test_knowledge_*.py")
    }
    assert knowledge == {*KNOWLEDGE_STORE, *KNOWLEDGE_USE}
    modules = {p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_workflow_*.py")}
    assert modules == {WORKFLOW_CONTRACT, *WORKFLOW_INTEGRATION}
    for part in parts:
        args = shlex.split(part["selection"])
        if "tests/contract" in args:
            assert "--ignore=" + WORKFLOW_CONTRACT in args
        if part["name"] == "other-tests":
            assert set(ignores(*WORKFLOW_INTEGRATION, *KNOWLEDGE_STORE, *KNOWLEDGE_USE)) <= set(
                args
            )
    consumer = jobs["tests" if family == "core-parts" else "postgres-evidence"]
    prefix = "core" if family == "core-parts" else "postgres"
    commands = [shlex.split(s["run"]) for s in consumer["steps"] if "run" in s]
    (reports,) = [
        a for a in commands if "tools/check_postgres_run.py" in a or a[:2] == ["python", "-c"]
    ]
    start = 3 if prefix == "core" else reports.index("tools/check_postgres_run.py") + 1
    assert sorted(reports[start:]) == sorted(f"{prefix}-{p['name']}.xml" for p in parts)
    (coverage,) = [a for a in commands if "combine" in a]
    assert sorted(coverage[coverage.index("combine") + 1 :]) == sorted(
        "coverage." + p["name"] for p in parts
    )


def test_only_the_scenario_knowledge_and_reversal_entries_extend_the_item_timeout():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    options = config["tool"]["pytest"]["ini_options"]
    assert options["faulthandler_timeout"] == 60
    assert options["faulthandler_exit_on_timeout"] is True
    assert "faulthandler" not in str(options["addopts"])

    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for family in ("core-parts", "postgres"):
        producer = workflow["jobs"][family]
        (command,) = [s["run"] for s in producer["steps"] if "pytest" in s.get("run", "")]
        assert command.count("${{ matrix.part.selection }}") == 1
        overridden = []
        for part in producer["strategy"]["matrix"]["part"]:
            args = shlex.split(command.replace("${{ matrix.part.selection }}", part["selection"]))
            if part["name"] in ITEM_TIMEOUTS:
                assert tuple(args[-2:]) == ITEM_TIMEOUTS[part["name"]], part
                overridden.append(part["name"])
        assert sorted(overridden) == sorted(ITEM_TIMEOUTS)
    # Also catch a shared option or an environment override outside the matrix.
    assert str(workflow).count("faulthandler_timeout=150") == 26
    assert str(workflow).count("faulthandler_timeout=300") == 2
    assert str(workflow).count("faulthandler") == 28


def test_postgres_parts_partition_the_default_collection(default_collection) -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["postgres"]
    parts = job["strategy"]["matrix"]["part"]
    names = {part["name"] for part in parts}
    assert len(names) == len(parts), "PostgreSQL part names must be distinct"

    evidence = [
        shlex.split(step["run"]) for step in jobs["postgres-evidence"]["steps"] if "run" in step
    ]
    for invocation, expected in (
        (
            "uv run --no-sync python tools/check_postgres_run.py",
            [f"postgres-{name}.xml" for name in names],
        ),
        (
            "uv run --no-sync python -W error -m coverage combine",
            [f"coverage.{name}" for name in names],
        ),
    ):
        prefix = shlex.split(invocation)
        (inputs,) = [args[len(prefix) :] for args in evidence if args[: len(prefix)] == prefix]
        assert sorted(inputs) == sorted(expected), invocation

    assert len(parts) == 28
    contract_modules = (
        "tests/acceptance/test_context_projection.py",
        "tests/acceptance/test_catalogue_identity.py",
    )
    verification_modules = (
        "tests/acceptance/test_s1_verification.py",
        "tests/acceptance/test_generated_verification.py",
        "tests/acceptance/test_verification_lifecycle.py",
        "tests/acceptance/test_verification_gate_conditions.py",
    )
    pinned_acceptance = ("tests/acceptance/test_retrieval_relevance.py", *PINNED_ACCEPTANCE)
    action_acceptance = (
        "tests/acceptance/test_s4_actions.py",
        "tests/acceptance/test_governed_execution_controls.py",
        "tests/acceptance/test_governed_planning.py",
    )
    action_resilience = (
        "tests/resilience/test_action_crash_recovery.py",
        "tests/resilience/test_compensation_claim.py",
        "tests/resilience/test_execution_fences.py",
        "tests/resilience/test_governed_plan_conflict.py",
    )
    suites = (
        "tests/perf",
        "tests/resilience",
        "tests/security",
        "tests/unit",
        "tests/integration/test_budget_ledger.py",
        "tests/integration/test_default_requirements.py",
    )
    pinned = (*PINNED_INTEGRATION, *POSTGRES_ONLY_PINS)
    # Bind each selection to its report name. A swap can preserve the full partition.
    expected_selections = {
        **WORKFLOW_SELECTIONS,
        **KNOWLEDGE_PARTS["postgres"],
        "contract-and-selected-acceptance": (
            "tests/contract",
            *contract_modules,
            *ignores(WORKFLOW_CONTRACT),
        ),
        "selected-verification-acceptance": verification_modules,
        "remaining-acceptance": (
            "tests/acceptance",
            *ignores(
                *contract_modules,
                *verification_modules,
                *pinned_acceptance,
                *action_acceptance,
                *KNOWLEDGE_LIFECYCLE,
            ),
        ),
        "action-acceptance": action_acceptance,
        "suites-and-requirements": (*suites, *ignores(*action_resilience)),
        "action-resilience": action_resilience,
        "governed-integration": GOVERNED_INTEGRATION,
        "other-tests": ignores(
            "tests/contract",
            "tests/acceptance",
            *suites,
            *pinned,
            *GOVERNED_INTEGRATION,
            *WORKFLOW_INTEGRATION,
            *KNOWLEDGE_STORE,
            *KNOWLEDGE_USE,
        ),
        "pinned": pinned,
        "pinned-acceptance": pinned_acceptance,
    }
    assert names == expected_selections.keys()
    for part in parts:
        name = part["name"]
        assert sorted(shlex.split(part["selection"])) == sorted(expected_selections[name]), name
    assert_partition(default_collection, parts)


@pytest.fixture(scope="module")
def default_collection():
    return collected()


@pytest.mark.parametrize("index", range(28))
def test_postgres_part_collects_its_exact_nodes(index, default_collection, tmp_path):
    """Run each real part separately to keep the item deadline independent of part count."""
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["postgres"]
    part = job["strategy"]["matrix"]["part"][index]
    (command,) = [step["run"] for step in job["steps"] if "pytest" in step.get("run", "")]
    run = command.replace("${{ matrix.part.name }}", part["name"])
    args = shlex.split(run.replace("${{ matrix.part.selection }}", part["selection"]))
    assert args[:4] == ["uv", "run", "--no-sync", "pytest"]
    report = tmp_path / f"{part['name']}.xml"
    selected = collected(*args[4:], f"--junitxml={report}")
    assert selected, part["name"]
    assert selected == selected_nodes(nodes_by_module(default_collection), part)


def configured_coverage_floor() -> Decimal:
    with (ROOT / "pyproject.toml").open("rb") as config:
        addopts = tomllib.load(config)["tool"]["pytest"]["ini_options"]["addopts"]
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--cov-fail-under", required=True, type=Decimal)
    configured, _ = parser.parse_known_args(
        shlex.split(addopts) if isinstance(addopts, str) else addopts
    )
    return configured.cov_fail_under


def matches_coverage_floor(flags: list[str], floor: Decimal) -> bool:
    number = re.fullmatch(r"--fail-under(?:=| )([0-9]+(?:\.[0-9]+)?)", " ".join(flags))
    return number is not None and Decimal(number[1]) == floor


def test_postgres_reports_enforce_the_configured_coverage_floor() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["postgres-evidence"]
    assert not job.get("env")
    steps = job["steps"]
    (combine,) = [s for s in steps if "coverage combine" in s.get("run", "")]
    reports = [
        step
        for step in steps[steps.index(combine) + 1 :]
        if "coverage report" in step.get("run", "")
    ]
    assert len(reports) == 3
    for step in (combine, *reports):
        assert not {"shell", "if"} & step.keys() and not step.get("env")
    floor = configured_coverage_floor()
    scopes = set()
    for report in reports:
        assert "\n" not in report["run"].strip()
        args = shlex.split(report["run"])
        assert args[:5] == ["uv", "run", "--no-sync", "coverage", "report"]
        assert matches_coverage_floor(args[6:], floor)
        scopes.add(args[5])
    assert scopes == {
        "--show-missing",
        "--include=*/eaief/model/*",
        "--include=*/eaief/adapters/storage/postgres/*",
    }


def test_core_parts_partition_directories_and_combine_their_coverage() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    producer, consumer = jobs["core-parts"], jobs["tests"]
    # Only evidence collection runs after a failed test. No failure is tolerated.
    (upload_step,) = [
        s for s in producer["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")
    ]
    (status_step,) = [
        s for s in consumer["steps"] if s.get("name") == "Check JUnit delivery and producer status"
    ]
    for job in (producer, consumer):
        assert "defaults" not in job
        (checkout,) = [s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
        assert checkout["with"] == {"persist-credentials": False}
        assert checkout["with"]["persist-credentials"] is False
        (setup,) = [s for s in job["steps"] if s.get("uses") == "./.github/actions/python"]
        assert setup["with"] == {"python": "${{ matrix.python }}"}
        for block in (job, *job["steps"]):
            assert "continue-on-error" not in block, block
            if block is consumer or block is upload_step or block is status_step:
                assert block["if"] == "${{ !cancelled() }}"
            else:
                assert "if" not in block, block
    matrix = producer["strategy"]["matrix"]
    parts = matrix["part"]
    assert len(parts) == len({part["name"] for part in parts}) == 22
    directories = ("tests/acceptance", "tests/contract", "tests/resilience")
    acceptance, contract, resilience = directories
    for directory in directories:
        path = (ROOT / directory).resolve()
        assert path.is_dir() and path.parent == (ROOT / "tests").resolve(), path
    for module in (*CORE_PINNED_ACCEPTANCE, *PINNED_ACCEPTANCE):
        path = (ROOT / module).resolve()
        assert path.is_file() and path.parent == (ROOT / acceptance).resolve(), path
    for module in PINNED_INTEGRATION:
        path = (ROOT / module).resolve()
        assert path.is_file() and path.parent == (ROOT / "tests/integration").resolve(), path

    # Match whole selections independently of part names or matrix ordering.
    # In particular, a coordinated exchange can partition every node but move a pinned module.
    expected_selections = [
        [contract, resilience, *ignores(WORKFLOW_CONTRACT)],
        *WORKFLOW_SELECTIONS.values(),
        KNOWLEDGE_STORE,
        KNOWLEDGE_USE,
        list(CORE_PINNED_ACCEPTANCE),
        [
            acceptance,
            *ignores(*CORE_PINNED_ACCEPTANCE, *PINNED_ACCEPTANCE, *KNOWLEDGE_LIFECYCLE),
        ],
        [*KNOWLEDGE_LIFECYCLE, *EXTENDED],
        ignores(
            *directories,
            *PINNED_INTEGRATION,
            *WORKFLOW_INTEGRATION,
            *KNOWLEDGE_STORE,
            *KNOWLEDGE_USE,
        ),
        [*PINNED_INTEGRATION, *PINNED_ACCEPTANCE],
    ]
    selections = [shlex.split(part["selection"]) for part in parts]
    assert sorted(map(sorted, selections)) == sorted(map(sorted, expected_selections))

    needs = consumer["needs"]
    assert "core-parts" in ([needs] if isinstance(needs, str) else needs)
    assert sorted(consumer["strategy"]["matrix"]["python"]) == sorted(matrix["python"])
    (test,) = [step for step in producer["steps"] if step.get("run", "").startswith("pytest ")]
    (storage,) = [s for s in producer["steps"] if s.get("uses") == "./.github/actions/gate-tree"]
    assert producer["steps"].index(storage) + 1 == producer["steps"].index(test)
    workflow_env = workflow.get("env", {})
    test_env = workflow_env | producer.get("env", {}) | test.get("env", {})
    assert set(test_env) == {"EAIEF_TEST_VECTOR", "COVERAGE_FILE"}
    part_name = "${{ matrix.part.name }}"
    junit = f"core-{part_name}.xml"
    run = test["run"].replace("${{ matrix.part.selection }}", "SELECTION")
    for part in parts:
        assert shlex.split(run.replace(part_name, part["name"])) == [
            "pytest",
            "-n",
            "2",
            "--dist=worksteal",
            "--max-worker-restart=0",
            "--cov-fail-under=0",
            f"--junitxml=core-{part['name']}.xml",
            "SELECTION",
        ]

    (upload,) = [
        step["with"]
        for step in producer["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    (download,) = [
        step["with"]
        for step in consumer["steps"]
        if step.get("uses", "").startswith("actions/download-artifact@")
    ]
    assert set(upload) == {"name", "path", "if-no-files-found"}
    assert set(download) - {"path"} == {"pattern", "merge-multiple"}
    coverage_file = test_env["COVERAGE_FILE"]
    assert part_name in coverage_file
    assert sorted(upload["path"].splitlines()) == sorted([coverage_file, junit])
    assert upload["if-no-files-found"] == "error"
    assert part_name in upload["name"] and "${{ matrix.python }}" in upload["name"]
    assert download["pattern"] == upload["name"].replace(part_name, "*")
    assert download["merge-multiple"] is True

    steps = consumer["steps"]
    (combine,) = [step for step in steps if "coverage combine" in step.get("run", "")]
    command = shlex.split(combine["run"])
    assert command[:6] == ["python", "-W", "error", "-m", "coverage", "combine"]
    destination = Path(download.get("path", "."))
    expected = [
        destination / Path(coverage_file.replace(part_name, p["name"])).name for p in matrix["part"]
    ]
    assert len(set(expected)) == len(expected), "Coverage filenames collide after download"
    assert sorted(map(Path, command[6:])) == sorted(expected)

    floor = configured_coverage_floor()

    def reports_at_floor(line: str, *, package: bool = False) -> bool:
        # Retain shell quoting: single quotes would prevent expansion of $package.
        words = line.replace("${package}", "$package").split()
        if words[:4] != ["python", "-m", "coverage", "report"]:
            return False
        flags = [word for word in words[4:] if word not in ("--show-missing", "-m")]
        if package:
            include = '--include="*/eaief/$package/*"'
            if include not in flags:
                return False
            flags.remove(include)
        else:
            flags = [
                flag
                for flag in flags
                if flag not in ("--include=*", '--include="*"', "--include='*'")
            ]
        return matches_coverage_floor(flags, floor)

    after = [step for step in steps[steps.index(combine) + 1 :] if "run" in step]
    whole_reports = [
        step for step in after if "\n" not in step["run"].strip() and reports_at_floor(step["run"])
    ]
    assert whole_reports
    (package_report,) = [
        step for step in after if step["run"].lstrip().startswith("for package in ")
    ]
    # Only the existing per-package loop specifies a shell in Core.
    for job in (producer, consumer):
        for step in job["steps"]:
            if "shell" in step:
                assert step is package_report and step["shell"] == "bash", step
    assert not workflow_env and not consumer.get("env")
    for step in (combine, *whole_reports, package_report):
        assert not step.get("env"), step
    header, body, end = [
        line.strip() for line in package_report["run"].splitlines() if line.strip()
    ]
    package_list, start = header.split(";")
    assert start.strip() == "do" and end == "done"
    packages = shlex.split(package_list)[3:]
    assert {"kernel", "services", "engine", "adapters", "cli", "ports", "adapters/parsers"} <= set(
        packages
    )
    assert reports_at_floor(body, package=True)


def nodes_by_module(default):
    modules: dict[str, set[str]] = {}
    for node in default:
        modules.setdefault(node.split("::", 1)[0], set()).add(node)
    return modules


def selected_nodes(modules, part):
    args = shlex.split(part["selection"])
    if part["name"] in ITEM_TIMEOUTS:
        assert tuple(args[-2:]) == ITEM_TIMEOUTS[part["name"]]
        args = args[:-2]
    include = {Path(arg) for arg in args if not arg.startswith("--")}
    exclude = {Path(arg.removeprefix("--ignore=")) for arg in args if arg.startswith("--ignore=")}
    selected: set[str] = set()
    for module, nodes in modules.items():
        path = Path(module)
        ancestors = {path, *path.parents}
        if (not include or include & ancestors) and exclude.isdisjoint(ancestors):
            selected.update(nodes)
    return selected


def assert_partition(default, parts):
    modules = nodes_by_module(default)
    seen: set[str] = set()
    for part in parts:
        selected = selected_nodes(modules, part)
        assert selected, part["name"]
        overlap = seen & selected
        assert not overlap, (part["name"], overlap)
        seen.update(selected)
    assert seen == default


def test_default_and_proof_partition_the_whole_suite(default_collection):
    default = default_collection
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert_partition(default, jobs["core-parts"]["strategy"]["matrix"]["part"])
    proof = collected("-m", "proof")
    whole = collected("-m", "")
    assert default.isdisjoint(proof)
    assert default | proof == whole
    for store in ("sqlite", "postgres"):
        sample = {n for n in default if n.startswith(HISTORY) and f"-{store}-" in n}
        exhaustive = {n for n in proof if n.startswith(HISTORY) and f"-{store}-" in n}
        assert len(sample) >= 5
        assert len(exhaustive) >= 50
        assert {n.replace(f"-{store}-", f"-{store}-proof-") for n in sample} <= exhaustive


def test_seeded_sample_exercises_the_variable_boundary_classes():
    samples = []
    for shard in DEFAULT_SHARDS:
        exercise_examples(shard, histories_for(shard), samples.append)
    assert len(set(samples)) >= 10
    assert {s.gap for s in samples} == {0, 1, 2, 3}
    assert {s.different for s in samples} == {False, True}
    offsets = [s.switch - (s.start + s.width) for s in samples]
    assert min(offsets) < 0 < max(offsets) and 0 in offsets


@pytest.mark.parametrize("store", ["sqlite", "postgres"])
def test_hosted_proof_command_fails_on_empty_selection_and_runs_its_store(pytester, store):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"][
        f"{store}-proof"
    ]
    (step,) = [s for s in job["steps"] if "pytest" in s.get("run", "")]
    assert not job.get("continue-on-error") and not step.get("continue-on-error")
    command = shlex.split(step["run"])
    assert command[:4] == ["uv", "run", "--no-sync", "pytest"]
    probe = pytester.makepyfile("""
        import pytest

        def test_ordinary():
            pass

        @pytest.mark.proof
        def test_sqlite():
            pass

        @pytest.mark.proof
        @pytest.mark.postgres
        def test_postgres():
            pass
    """)
    args = ["-c", str(ROOT / "pyproject.toml"), *command[4:], "-v"]
    empty = pytester.runpytest_subprocess(*args, f"{probe}::test_ordinary")
    assert empty.ret == pytest.ExitCode.NO_TESTS_COLLECTED
    positive = pytester.runpytest_subprocess(*args, str(probe))
    assert positive.ret == pytest.ExitCode.OK
    positive.assert_outcomes(passed=1, deselected=2)
    positive.stdout.fnmatch_lines([f"*::test_{store} PASSED*"])
