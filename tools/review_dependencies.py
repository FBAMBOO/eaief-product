"""Review the complete uv lock against public release metadata and write its licence inventory."""

import errno
import json
import re
import socket
import sys
import tomllib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SCOPE_LABELS = {"shipped": "Shipped", "build-development": "Build / development"}
ExceptionKey = tuple[str, str, str]

# Exact releases with legacy metadata were classified from their shipped notices.
# The tokenizers wheel omits its notice. Its sdist and matching source tag supply the licence.
REVIEWED = {
    ("aiosignal", "1.4.0"): "Apache-2.0",
    ("fastuuid", "0.14.0"): "BSD-3-Clause",
    ("hyperframe", "6.1.0"): "MIT",
    ("jinja2", "3.1.6"): "BSD-3-Clause",
    ("python-dateutil", "2.9.0.post0"): "Apache-2.0 AND BSD-3-Clause",
    ("s3transfer", "0.19.3"): "Apache-2.0",
    ("tiktoken", "0.14.0"): "MIT",
    ("tokenizers", "0.23.3"): "Apache-2.0",
    ("sqlite-vec", "0.1.6"): "MIT OR Apache-2.0",
    ("aiosqlite", "0.22.1"): "MIT",
    ("cedarpy", "4.12.2"): "Apache-2.0",
    ("defusedxml", "0.7.1"): "PSF-2.0",
    ("colorama", "0.4.6"): "BSD-3-Clause",
    ("pathspec", "1.1.1"): "MPL-2.0",
    ("rfc8785", "0.1.4"): "Apache-2.0",
    ("sortedcontainers", "2.4.0"): "Apache-2.0",
    ("trove-classifiers", "2026.9.21.13"): "Apache-2.0",
}
PERMITTED = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0", "Python-2.0"}


# Exact release spellings of permissive licences, reviewed against the upstream notices.
REVIEWED_PERMISSIVE = {("cffi", "2.1.1", "MIT-0"), ("pywin32", "312", "PSF")}


def permitted(expression: str) -> bool:
    """Accept a simple SPDX alternative only when all its conjuncts are permitted."""
    if "(" in expression or ")" in expression:
        return False
    return any(
        all(term in PERMITTED for term in alternative.split(" AND "))
        for alternative in expression.split(" OR ")
    )


def load_exceptions(path: Path) -> dict[ExceptionKey, tuple[str, ...]]:
    """Load exact approval keys and their decisions, rejecting malformed or ambiguous entries."""
    with path.open("rb") as stream:
        policy = tomllib.load(stream)
    if set(policy) != {"exception"} or not isinstance(policy["exception"], list):
        raise ValueError("expected an exception array and no other top-level fields")
    fields = {"distribution", "licence", "scope", "approved_by", "decision", "date", "reason"}
    approvals = {}
    for number, entry in enumerate(policy["exception"], start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"exception {number}: expected a table")
        extension = (
            entry.pop("additional_decision", None)
            if entry.get("distribution") == "certifi"
            else None
        )
        if set(entry) != fields:
            missing = sorted(fields - entry.keys())
            unknown = sorted(entry.keys() - fields)
            raise ValueError(
                f"exception {number}: missing fields {missing}, unknown fields {unknown}"
            )
        if not all(isinstance(value, str) and value.strip() for value in entry.values()):
            raise ValueError(f"exception {number}: fields must be non-empty strings")
        if entry["scope"] not in SCOPE_LABELS or entry["approved_by"] != "Architect":
            raise ValueError(f"exception {number}: invalid scope or approving authority")
        if not re.fullmatch(
            r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+#issuecomment-\d+", entry["decision"]
        ):
            raise ValueError(f"exception {number}: decision must link to a pull request comment")
        date.fromisoformat(entry["date"])
        key = (entry["distribution"], entry["licence"], entry["scope"])
        if key in approvals:
            raise ValueError(f"exception {number}: duplicate approval {key}")
        decisions = (entry["decision"],)
        if extension is not None:
            if (
                key != ("certifi", "MPL-2.0", "shipped")
                or not isinstance(extension, str)
                or not re.fullmatch(
                    r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+#issuecomment-\d+", extension
                )
            ):
                raise ValueError(f"exception {number}: invalid additional decision")
            decisions += (extension,)
        approvals[key] = decisions
    return approvals


def scoped_dependencies(packages: list[dict]) -> list[tuple[dict, str, set[str]]]:
    """Classify locked releases across platforms, following the extras selected on each edge."""
    by_name: dict[str, list[int]] = defaultdict(list)
    for index, package in enumerate(packages):
        by_name[package["name"]].append(index)
    root = next(i for i, p in enumerate(packages) if p["source"].get("editable") == ".")
    # A shared client can be installed by several extras. Preserve each origin
    # through nested features, version forks and cycles, including development.
    pending: list[tuple[int, str | None, str]] = [(root, None, "core")]
    pending.extend(
        (root, extra, extra) for extra in packages[root].get("optional-dependencies", {})
    )
    expanded: set[tuple[int, str | None, str]] = set()
    origins: dict[int, set[str]] = defaultdict(set)
    while pending:
        state = pending.pop()
        if state in expanded:
            continue
        expanded.add(state)
        index, extra, origin = state
        origins[index].add(origin)
        package = packages[index]
        dependencies = (
            package.get("dependencies", [])
            if extra is None
            else package.get("optional-dependencies", {}).get(extra, [])
        )
        for edge in dependencies:
            for target in by_name[edge["name"]]:
                # Universal locks can distinguish releases by both version and source.
                if any(
                    key in edge and edge[key] != packages[target][key]
                    for key in ("version", "source")
                ):
                    continue
                pending.append((target, None, origin))
                pending.extend((target, feature, origin) for feature in edge.get("extra", []))
    return [
        (p, "shipped" if origins[i] - {"dev"} else "build-development", origins[i])
        for i, p in enumerate(packages)
        if i != root
    ]


def is_public_release(package: dict) -> bool:
    return package["source"].get("registry", "").rstrip("/") == "https://pypi.org/simple"


def registry_document(url: str) -> dict:
    """Retry only a lost connection or timeout. Registry and review findings are terminal."""
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                return json.load(response)
        except HTTPError:
            raise
        except OSError as error:
            cause = error.reason if isinstance(error, URLError) else error
            transient = isinstance(cause, (ConnectionError, TimeoutError, socket.gaierror)) or (
                isinstance(cause, OSError)
                and cause.errno in (errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH)
            )
            if not transient or attempt == 2:
                raise
            sleep(0.25 * (attempt + 1))
    raise AssertionError("Unreachable registry retry state")


def check_release_hashes(package: dict, document: dict) -> None:
    artifacts = list(package.get("wheels", []))
    if "sdist" in package:
        artifacts.append(package["sdist"])
    if not artifacts:
        return
    hashes = {item["filename"]: item["digests"]["sha256"] for item in document["urls"]}
    for artifact in artifacts:
        filename = unquote(urlsplit(artifact["url"]).path.rsplit("/", 1)[-1])
        if artifact["hash"] != f"sha256:{hashes.get(filename)}":
            raise ValueError(f"The registry digest does not match the lock for {filename}.")


def release(package: dict) -> tuple[str, str, str, list[str]]:
    name, version = package["name"], package["version"]
    # Only public dependency coordinates leave the checkout.
    if not is_public_release(package):
        return name, version, "Unreviewed source", []
    document = registry_document(f"https://pypi.org/pypi/{name}/{version}/json")
    check_release_hashes(package, document)
    info = document["info"]
    expression = (
        info.get("license_expression") or REVIEWED.get((name, version)) or info.get("license")
    )
    if not expression or "\n" in expression:
        expression = "Unclassified"
    advisories = [
        item["id"] for item in document.get("vulnerabilities", []) if not item.get("withdrawn")
    ]
    return name, version, expression, advisories


def main(root: Path = ROOT) -> int:
    """Write the observed inventory and return a failure for any unresolved review item."""
    with (root / "uv.lock").open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    project = next(p for p in packages if p["source"].get("editable") == ".")
    direct = {
        edge["name"]
        for edges in (
            project.get("dependencies", []),
            *project.get("optional-dependencies", {}).values(),
        )
        for edge in edges
    }
    dependencies = scoped_dependencies(sorted(packages, key=lambda p: (p["name"], p["version"])))
    problems = []
    try:
        approvals = load_exceptions(root / "docs/development/licence-exceptions.toml")
    except (OSError, ValueError) as error:
        problems.append(f"licence-exceptions.toml: {error}")
        approvals = {}
    applied = set()
    scoped_names = {name for name, _, _ in approvals}
    lines = [
        "# Third-party dependencies",
        "",
        "Generated from `uv.lock` by `python tools/review_dependencies.py` for all locked platforms.",
        "Shipped dependencies are reachable from the project or any extra other than `dev`.",
        "Older releases use the licence text distributed in the wheel where SPDX metadata is unavailable.",
        "",
        "| Distribution | Version | Licence | Scope | Approval |",
        "|---|---|---|---|---|",
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = pool.map(release, (package for package, _, _ in dependencies))
        for (package, scope, origins), (name, version, expression, advisories) in zip(
            dependencies, results, strict=True
        ):
            public = is_public_release(package)
            label = f"[{name}](https://pypi.org/project/{name}/{version}/)" if public else name
            key = (name, expression, scope)
            decisions = approvals.get(key) if public else None
            if decisions and name in {"certifi", "tqdm", "regex"}:
                allowed = {"litellm"}
                if name == "certifi" and len(decisions) == 2:
                    allowed.add("mcp")
                unexpected = origins - allowed
                if name in direct:
                    problems.append(f"{name} requires a transitive dependency.")
                    decisions = None
                if unexpected or not origins:
                    for route in sorted(unexpected):
                        problems.append(f"{name} via {route} requires a separate licence decision.")
                    decisions = None
            if decisions:
                applied.add(key)
            elif name in scoped_names or not (
                permitted(expression) or (name, version, expression) in REVIEWED_PERMISSIVE
            ):
                problems.append(
                    f"{name} {version}: {expression} requires licence review ({SCOPE_LABELS[scope]})."
                )
            approval = (
                " · ".join(f"[Architect decision]({url})" for url in decisions)
                if decisions
                else "—"
            )
            lines.append(
                f"| {label} | {version} | {expression} | {SCOPE_LABELS[scope]} | {approval} |"
            )
            problems.extend(f"{name} {version}: open advisory {item}." for item in advisories)
    lines.extend(
        [
            "",
            "## External tools",
            "",
            "The real OPA conformance job uses the OPA 1.23.0 executable under Apache-2.0. "
            "CI verifies the published binary's SHA-256 before use. "
            "[Release and licence](https://github.com/open-policy-agent/opa/blob/v1.23.0/LICENSE)",
            "",
            "The optional PostgreSQL vector cell uses pgvector 0.8.7 under the PostgreSQL License. "
            "[Release and licence](https://github.com/pgvector/pgvector/blob/v0.8.7/LICENSE)",
            "",
            "The local repository connector uses the operator's Git executable for `init`, "
            "`ls-tree` and `cat-file` in an isolated bare repository. Git is independently "
            "distributed under GPL-2.0-only. The EAIEF wheel and sdist contain no Git executable "
            "or Git code. [Git licence](https://github.com/git/git/blob/v2.53.0/COPYING)",
        ]
    )
    for name, expression, scope in sorted(approvals.keys() - applied):
        problems.append(
            f"Unused licence exception: {name}, {expression}, {scope} matched no locked release."
        )
    for key in sorted(applied):
        print(f"Applied licence exception: {', '.join(key)} — {', '.join(approvals[key])}")
    path = root / "docs/development/third-party.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(dependencies)} locked dependencies to docs/development/third-party.md.")
    for problem in problems:
        print(problem, file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
