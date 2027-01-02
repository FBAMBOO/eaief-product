import json
import os
import runpy
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path
from xml.etree import ElementTree

import pytest
import yaml

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "tools/check_postgres_run.py"
CHECK = runpy.run_path(str(CHECKER))
PARTS = CHECK["PARTS"]


def _pull_lines(job):
    assert not {"if", "continue-on-error", "defaults"} & job.keys()
    steps = job["steps"]
    (pull,) = [s for s in steps if "docker pull" in s.get("run", "")]
    (test,) = [s for s in steps if "pytest" in shlex.split(s.get("run", ""))]
    assert steps.index(pull) < steps.index(test)
    assert not {"if", "env", "continue-on-error", "shell"} & pull.keys()
    return pull["run"].splitlines()


def _check_retry(lines):
    # Pin the complete retry and exit paths without running workflow code in pytest.
    assert lines == [
        "for attempt in 1 2 3; do",
        '  echo "Pulling $image (attempt $attempt/3)"',
        '  if docker pull "$image"; then',
        "    exit 0",
        "  fi",
        '  if [ "$attempt" -eq 3 ]; then',
        "    exit 1",
        "  fi",
        '  sleep "$((15 * attempt))"',
        "done",
    ]


def test_postgres_proof_retries_its_fixture_before_pytest():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert "defaults" not in workflow
    job = workflow["jobs"]["postgres-proof"]
    assert job["env"]["EAIEF_TEST_PG_MAJOR"] == "19"
    lines = _pull_lines(job)
    assert lines[0] == 'image="postgres:$EAIEF_TEST_PG_MAJOR"'
    _check_retry(lines[1:])


def test_postgres_pulls_each_fixture_image_before_pytest(tmp_path_factory, monkeypatch):
    from types import SimpleNamespace

    from tests.storage import fixtures

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["postgres"]
    lines = _pull_lines(job)
    _check_retry(lines[5:])

    # Capture the exact Compose service before startup, including on Core
    # installations without a PostgreSQL driver or a Docker daemon.
    images = {}

    def capture(args, **kwargs):
        if "up" in args:
            service = json.loads(Path(args[args.index("-f") + 1]).read_text(encoding="utf-8"))
            images[major, vector] = service["services"]["db"]["image"]
            raise InterruptedError("Captured before startup")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(
        fixtures, "subprocess", SimpleNamespace(run=capture, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setattr(fixtures, "shutil", SimpleNamespace(which=lambda _: "docker"))
    monkeypatch.setattr(
        fixtures, "importlib", SimpleNamespace(util=SimpleNamespace(find_spec=lambda _: True))
    )
    for key in ("EAIEF_TEST_PG_ADMIN", "EAIEF_TEST_PG_APP"):
        monkeypatch.delenv(key, raising=False)
    matrix = job["strategy"]["matrix"]
    for major in matrix["database"]:
        for minor in matrix["python"]:
            vector = major == "19" and minor == "3.15"
            monkeypatch.setenv("EAIEF_TEST_PG_MAJOR", major)
            monkeypatch.setenv("EAIEF_TEST_VECTOR", "postgres" if vector else "absent")
            with pytest.raises(InterruptedError, match="Captured before startup"):
                next(fixtures.pg_urls.__wrapped__(tmp_path_factory))
    assert set(images) == {("14", False), ("19", False), ("19", True)}
    for (major, vector), image in images.items():
        assert lines[0] == 'if [ "$EAIEF_TEST_VECTOR" = postgres ]; then'
        assert lines[2] == "else" and lines[4] == "fi"
        assignment = lines[1 if vector else 3].replace("$EAIEF_TEST_PG_MAJOR", major)
        assert shlex.split(assignment) == [f"image={image}"]


def test_postgres_jobs_keep_the_fixture_and_tool_environment() -> None:
    github = ROOT / ".github"
    workflow = yaml.safe_load((github / "workflows/ci.yml").read_text(encoding="utf-8"))
    assert "defaults" not in workflow
    # An extra step could affect later commands through a script or GITHUB_PATH.
    # Only commands with separately checked arguments use a prefix.
    checkout = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
    python = "./.github/actions/python"
    upload = "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
    download = "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
    delivery = "Check JUnit delivery and producer status"
    cell = "postgres-${{ matrix.database }}-${{ matrix.python }}"
    part = "${{ matrix.part.name }}"
    inputs = {
        checkout: {"persist-credentials": False},
        python: {"python": "${{ matrix.python }}"},
        upload: {
            "name": f"{cell}-{part}",
            "path": f"coverage.{part}\npostgres-{part}.xml\n",
            "if-no-files-found": "error",
        },
        download: {"pattern": f"{cell}-*", "merge-multiple": True},
    }
    common = [("uses", checkout), ("uses", python)]
    sync = "uv sync --locked --extra dev"
    vector = "${{ matrix.database == '19' && matrix.python == '3.15' && '--extra vector' || '' }}"
    report = ("prefix", "uv run --no-sync coverage report")
    expected = {
        "postgres": [
            *common,
            ("run", f"{sync} --extra postgres {vector}"),
            ("name", "Pull the PostgreSQL fixture image before pytest"),
            ("name", "Record available processors"),
            ("uses", "./.github/actions/gate-tree"),
            ("prefix", "uv run --no-sync pytest"),
            ("uses", upload),
        ],
        "postgres-evidence": [
            *common,
            ("run", sync),
            ("uses", download),
            ("name", delivery),
            ("prefix", "uv run --no-sync python tools/check_postgres_run.py"),
            ("prefix", "uv run --no-sync python -W error -m coverage combine"),
            report,
            report,
            report,
        ],
    }
    for name, sequence in expected.items():
        job = workflow["jobs"][name]
        assert "defaults" not in job
        assert len(job["steps"]) == len(sequence), name
        for step, (key, value) in zip(job["steps"], sequence, strict=True):
            assert "shell" not in step, step
            assert "GITHUB_ENV" not in step.get("run", ""), name
            kind = "uses" if key == "uses" else "run"
            assert step.keys() & {"uses", "run"} == {kind}, step
            if value in (upload, delivery):
                assert step["if"] == "${{ !cancelled() }}", step
            else:
                assert "if" not in step, step
            if value in inputs:
                assert step["with"] == inputs[value], step
                # In Python 0 and 1 compare equal to False and True.
                if value == checkout:
                    assert step["with"]["persist-credentials"] is False
                if value == download:
                    assert step["with"]["merge-multiple"] is True
            if value == "Record available processors":
                assert step["run"] == "nproc"
            if key == "prefix":
                prefix = value.split()
                assert shlex.split(step["run"])[: len(prefix)] == prefix, step
            else:
                assert step[key] == value, step

    # Local actions can export values to later steps outside the job's declared env.
    action = (github / "actions/python/action.yml").read_text(encoding="utf-8")
    assert action.count("GITHUB_ENV") == 2
    (interpreter,) = [
        step
        for step in yaml.safe_load(action)["runs"]["steps"]
        if step.get("uses", "").startswith("actions/setup-python@")
    ]
    assert interpreter["with"]["python-version"] == "${{ inputs.python }}"
    # uv sync can pick a different interpreter even when setup-python got the matrix value.
    assert not (ROOT / ".python-version").exists()
    setup = (github / "actions/gate-tree/setup.js").read_text(encoding="utf-8")
    assert 'if (process.env.GITHUB_EVENT_NAME === "pull_request") {' in setup.splitlines()
    assert setup.count("GITHUB_ENV") == 1
    exports = r"""fs.appendFileSync(process.env.GITHUB_ENV, [
    `EAIEF_GATE_TREE=${root}`,
    `PYTEST_DEBUG_TEMPROOT=${memory}`,
    `PYTHONPATH=${[__dirname, process.env.PYTHONPATH].filter(Boolean).join(":")}`,
    "PYTEST_PLUGINS=gate_tree",
    "",
  ].join("\n"));"""
    assert exports in setup

    forbidden = (
        b"EAIEF_TEST_PG_ADMIN",
        b"EAIEF_TEST_PG_APP",
        b"PYTEST_ADDOPTS",
        b"COVERAGE_RCFILE",
    )
    for path in github.rglob("*"):
        if path.is_file():
            content = path.read_bytes()
            for key in forbidden:
                assert key not in content, path


def test_postgres_evidence_files_match_matrix_parts() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    postgres = jobs["postgres"]
    # Explicit database URLs would make the two workers share a service. Check
    # each scope separately so a step cannot mask an unexpected inherited key.
    assert not workflow.get("env")
    assert postgres["env"] == {
        "EAIEF_TEST_PG_MAJOR": "${{ matrix.database }}",
        "EAIEF_TEST_REQUIRE_POSTGRES": "1",
        "EAIEF_TEST_VECTOR": (
            "${{ matrix.database == '19' && matrix.python == '3.15' && 'postgres' || 'absent' }}"
        ),
    }
    evidence = jobs["postgres-evidence"]
    matrix = postgres["strategy"]["matrix"]
    assert set(matrix) == {"database", "python", "part"}
    assert evidence["strategy"]["matrix"] == {axis: matrix[axis] for axis in ("database", "python")}
    parts = [part["name"] for part in matrix["part"]]
    assert len(parts) == len(set(parts)) == 31
    assert Counter(parts) == Counter(PARTS)

    steps = postgres["steps"]
    (test_step,) = [step for step in steps if "pytest" in shlex.split(step.get("run", ""))]
    (upload_paths,) = [
        step["with"]["path"]
        for step in steps
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    matrix_name = "${{ matrix.part.name }}"
    assert "shell" not in test_step
    assert test_step["env"] == {"COVERAGE_FILE": f"coverage.{matrix_name}"}
    assert "\n" not in test_step["run"].strip()
    command = test_step["run"].replace("${{ matrix.part.selection }}", "SELECTION")
    expected_reports = []
    expected_coverage = []
    for part in parts:
        report = f"postgres-{part}.xml"
        assert shlex.split(command.replace(matrix_name, part)) == [
            "uv",
            "run",
            "--no-sync",
            "pytest",
            "-n",
            "2",
            "--dist=worksteal",
            "--max-worker-restart=0",
            "--durations=25",
            "--durations-min=0",
            "--cov-fail-under=0",
            f"--junitxml={report}",
            "SELECTION",
        ]
        coverage_file = f"coverage.{part}"
        uploaded = upload_paths.replace(matrix_name, part).split()
        assert Counter(uploaded) == Counter([report, coverage_file])
        expected_reports.append(report)
        expected_coverage.append(coverage_file)

    commands = [(step, shlex.split(step["run"])) for step in evidence["steps"] if "run" in step]
    checker = "tools/check_postgres_run.py"
    ((check_step, check),) = [(step, args) for step, args in commands if checker in args]
    assert set(check_step) == {"run"}
    assert check[:5] == ["uv", "run", "--no-sync", "python", checker]
    assert Counter(check[5:]) == Counter(expected_reports)
    (combine,) = [args for _, args in commands if ("coverage", "combine") in pairwise(args)]
    assert Counter(combine[combine.index("combine") + 1 :]) == Counter(expected_coverage)


@pytest.mark.parametrize(
    "family,consumer,prefix",
    [("core-parts", "tests", "core"), ("postgres", "postgres-evidence", "postgres")],
)
def test_workflow_producers_and_evidence_are_complete(family, consumer, prefix):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    parts = {
        part["name"]: shlex.split(part["selection"])
        for part in jobs[family]["strategy"]["matrix"]["part"]
    }
    scenarios = (
        "workflow-limits",
        "workflow-runtime",
        "workflow-spans",
        "workflow-recovery",
        "workflow-upgrade",
        "workflow-human",
        "workflow-actions",
        "workflow-repeats",
        "workflow-effects",
        "workflow-ballots",
        "workflow-interruptions",
        "workflow-receipts",
        "workflow-reviews",
    )
    assert parts["knowledge-store"] == [
        "tests/integration/test_knowledge_storage.py",
        "tests/integration/test_knowledge_ordering.py",
    ]
    # PostgreSQL splits the second Core selection by measured case seconds (ruling 327).
    knowledge = {
        "knowledge-use-a": ("context", "derived", "preservation", "reviews", "use", "verification"),
        "knowledge-use-b": (
            "deletion",
            "feedback",
            "flags",
            "learning",
            "notices",
            "restart",
            "tasks",
        ),
    }
    if family == "postgres":
        knowledge["knowledge-use-b"] = ("deletion", "learning", "tasks")
        knowledge["knowledge-use-c"] = ("feedback", "flags", "notices", "restart")
        scenarios += ("workflow-action-publication",)
    assert {name: part for name, part in parts.items() if name.startswith("knowledge-use")} == {
        name: [f"tests/integration/test_knowledge_{n}.py" for n in names]
        for name, names in knowledge.items()
    }
    dedicated = ("workflow-kit", *scenarios, "workflow-reversals")
    assert parts["workflow-reversals"] == [
        "tests/integration/test_workflow_reversals.py",
        "-o",
        "faulthandler_timeout=300",
    ]
    parts["workflow-reversals"] = parts["workflow-reversals"][:-2]
    for name in scenarios:
        assert parts[name][-2:] == ["-o", "faulthandler_timeout=150"]
        parts[name] = parts[name][:-2]
    sources = [p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_workflow_*.py")]
    # The PostgreSQL action module has two owners, each with distinct function selectors.
    action_module = "tests/integration/test_workflow_actions.py"
    split = {"workflow-actions", "workflow-action-publication"} if family == "postgres" else set()
    for name in split:
        assert parts[name] and all(arg.startswith(action_module + "::test_") for arg in parts[name])
    whole = Counter(path for name in dedicated if name not in split for path in parts[name])
    if split:
        whole[action_module] += 1
    assert whole == Counter(sources)
    for path in sources:
        module = Path(path)
        owners = []
        for name, selection in parts.items():
            include = [arg.partition("::")[0] for arg in selection if not arg.startswith("--")]
            ignore = [arg.split("=", 1)[1] for arg in selection if arg.startswith("--ignore=")]
            if (not include or any(module.is_relative_to(root) for root in include)) and not any(
                module.is_relative_to(root) for root in ignore
            ):
                owners.append(name)
        if split and path == action_module:
            assert set(owners) == split
        else:
            assert len(owners) == 1 and owners[0] in dedicated
    commands = [shlex.split(step["run"]) for step in jobs[consumer]["steps"] if "run" in step]
    (reports,) = [c for c in commands if any(arg.endswith(".xml") for arg in c)]
    (coverage,) = [c for c in commands if ("coverage", "combine") in pairwise(c)]
    assert Counter(a for a in reports if a.endswith(".xml")) == Counter(
        f"{prefix}-{p}.xml" for p in parts
    )
    assert Counter(coverage[coverage.index("combine") + 1 :]) == Counter(
        "coverage." + p for p in parts
    )


def _postgres_suite(names: Iterable[str]) -> ElementTree.Element:
    root = ElementTree.Element("testsuite")
    for name in names:
        case = ElementTree.SubElement(root, "testcase", name=name)
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(properties, "property", name="storage_backend", value="postgres")
    return root


def test_postgres_evidence_requires_executed_cases_and_refuses_skips(tmp_path):
    root = _postgres_suite(sorted(CHECK["REQUIRED"]))
    path = tmp_path / "run.xml"
    doc = ElementTree.ElementTree(root)
    doc.write(path)
    assert CHECK["check"](path) == len(CHECK["REQUIRED"])
    omitted = root[-1]
    ElementTree.SubElement(omitted, "skipped")
    doc.write(path)
    with pytest.raises(ValueError, match="unsuccessful cases"):
        CHECK["check"](path)
    root.remove(omitted)
    doc.write(path)
    with pytest.raises(ValueError, match="Missing PostgreSQL"):
        CHECK["check"](path)


def test_postgres_evidence_refuses_one_missing_grant_parameter(tmp_path):
    path = tmp_path / "grants.xml"
    grant = "test_tenant_function_requires_its_grant"
    absent = f"{grant}[asyncio-eaief_current_tenant()]"
    kept = f"{grant}[asyncio-eaief_bind_tenant(text)]"
    assert {absent, kept} <= CHECK["REQUIRED"]
    root = _postgres_suite(CHECK["REQUIRED"] - {absent})
    ElementTree.ElementTree(root).write(path)
    with pytest.raises(ValueError) as refused:
        CHECK["check"](path)
    assert absent in str(refused.value) and kept not in str(refused.value)


@pytest.fixture
def reports(tmp_path: Path) -> list[Path]:
    names = sorted(CHECK["REQUIRED"])
    paths = []
    for index, part in enumerate(PARTS):
        path = tmp_path / f"postgres-{part}.xml"
        ElementTree.ElementTree(_postgres_suite(names[index :: len(PARTS)])).write(path)
        paths.append(path)
    return paths


def _check_reports(reports: list[Path]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, CHECKER, *reports], capture_output=True, encoding="utf-8", check=False
    )


def test_postgres_evidence_checks_each_report_once(reports: list[Path], monkeypatch) -> None:
    result = _check_reports(reports)
    assert result.returncode == 0, result.stderr
    assert f"{len(CHECK['REQUIRED'])} PostgreSQL tests executed successfully" in result.stdout

    parsed = []
    parse = ElementTree.parse

    def record(path):
        parsed.append(path)
        return parse(path)

    monkeypatch.setattr(ElementTree, "parse", record)
    assert CHECK["check_cell"](reports) == len(CHECK["REQUIRED"])
    assert Counter(parsed) == Counter(reports)

    # Reject both a duplicate and a well-formed report from an unlisted part before parsing.
    unknown = reports[0].with_name("postgres-unknown.xml")
    unknown.write_bytes(reports[0].read_bytes())
    for extra in (reports[0], unknown):
        with pytest.raises(ValueError, match="unexpected reports") as refused:
            CHECK["check_cell"]([*reports, extra])
        assert extra.name in str(refused.value)
        assert Counter(parsed) == Counter(reports)

    # Preserve the count while substituting a second copy of a different report.
    for index, path in enumerate(reports):
        duplicate = reports[index - 1]
        replaced = reports.copy()
        replaced[index] = duplicate
        with pytest.raises(ValueError, match="Missing PostgreSQL reports") as refused:
            CHECK["check_cell"](replaced)
        assert path.name in str(refused.value) and duplicate.name in str(refused.value)
    assert Counter(parsed) == Counter(reports)

    # All required cases still exist elsewhere when an entire part is empty.
    first, second = reports[:2]
    suite = parse(second)
    suite.getroot().extend(parse(first).getroot())
    suite.write(second)
    ElementTree.ElementTree(_postgres_suite([])).write(first)
    with pytest.raises(ValueError, match="No test cases"):
        CHECK["check_cell"](reports)


@pytest.mark.parametrize(
    "part", ["contract-and-selected-acceptance", "suites-and-requirements", "other-tests"]
)
@pytest.mark.parametrize("problem", ["omitted", "missing-file", "skipped", "failure", "error"])
def test_postgres_evidence_refuses_bad_report(reports: list[Path], part: str, problem: str) -> None:
    index = PARTS.index(part)
    path = reports[index]
    suite = ElementTree.parse(path)
    names = [case.attrib["name"] for case in suite.iter("testcase")]
    if problem == "omitted":
        reports.pop(index)
        expected = f"ValueError: Missing PostgreSQL reports {[path.name]}, unexpected reports []"
    elif problem == "missing-file":
        path.unlink()
        expected = f"FileNotFoundError: [Errno 2] No such file or directory: {str(path)!r}"
    else:
        ElementTree.SubElement(suite.getroot()[0], problem)
        suite.write(path)
        expected = f"ValueError: Missing PostgreSQL cases [], unsuccessful cases [{names[0]!r}]"

    result = _check_reports(reports)
    assert result.returncode == 1, result.stdout
    assert result.stderr.splitlines()[-1] == expected


@pytest.mark.parametrize(
    ("producer_name", "consumer_name", "prefix"),
    [("core-parts", "tests", "core"), ("postgres", "postgres-evidence", "postgres")],
)
def test_failed_test_reports_survive_but_never_pass_evidence(
    tmp_path, producer_name, consumer_name, prefix
):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    producer, consumer = jobs[producer_name], jobs[consumer_name]
    steps = producer["steps"]
    (test,) = [s for s in steps if "pytest" in shlex.split(s.get("run", ""))]
    (upload,) = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert steps.index(test) < steps.index(upload)
    assert "if" not in producer and "if" not in test
    assert consumer["needs"] == producer_name
    delivery = consumer["steps"]
    (download,) = [
        s for s in delivery if s.get("uses", "").startswith("actions/download-artifact@")
    ]
    (check,) = [s for s in delivery if s.get("name") == "Check JUnit delivery and producer status"]
    assert delivery.index(check) == delivery.index(download) + 1
    assert upload["if"] == consumer["if"] == check["if"] == "${{ !cancelled() }}"
    assert all("continue-on-error" not in s for s in (producer, consumer, *steps, *delivery))
    env = check["env"]
    assert env["PRODUCER"] == "${{ needs." + producer_name + ".result }}"
    expected = [f"{prefix}-{part['name']}.xml" for part in producer["strategy"]["matrix"]["part"]]
    assert Counter(env["REPORTS"].split()) == Counter(expected)

    def check_status(upstream, code, message=""):
        result = subprocess.run(
            ["bash", "-e", "-c", check["run"]],
            cwd=tmp_path,
            env={**os.environ, **env, "PRODUCER": upstream},
            timeout=10,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == code, result
        assert message in result.stdout

    # Exercise the actual evidence command with one mutation at a time.
    good = b"<testsuite><testcase name='control'/></testsuite>"
    for name in expected:
        (tmp_path / name).write_bytes(good)
    check_status("success", 0)
    check_status("failure", 1, "upstream test matrix did not succeed")
    sample = tmp_path / expected[-1]
    for tag in ("failure", "error"):
        sample.write_bytes(f"<testsuite><testcase><{tag}/></testcase></testsuite>".encode())
        assert ElementTree.parse(sample).find(f".//{tag}") is not None
        for status in ("failure", "success"):
            check_status(status, 1, f"tests failed, report present: {sample.name}")
        sample.write_bytes(good)
        assert sample.read_bytes() == good
        check_status("success", 0)
    sample.unlink()
    assert not sample.exists()
    for status in ("failure", "success"):
        check_status(status, 1, f"report missing: {sample.name}")
    sample.write_bytes(good)
    assert all((tmp_path / name).read_bytes() == good for name in expected)
    check_status("success", 0)
