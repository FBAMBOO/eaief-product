"""Review the complete uv lock against public release metadata and write its licence inventory."""

import json
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

# These wheels predate SPDX metadata. The exact releases' bundled licence texts were read.
REVIEWED = {
    ("colorama", "0.4.6"): "BSD-3-Clause",
    ("pathspec", "1.1.1"): "MPL-2.0",
    ("rfc8785", "0.1.4"): "Apache-2.0",
    ("trove-classifiers", "2026.9.21.13"): "Apache-2.0",
}
PERMITTED = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0"}


def permitted(expression: str) -> bool:
    """Accept reviewed simple SPDX alternatives. Unrecognised expressions need review."""
    return (
        any(option in PERMITTED for option in expression.split(" OR "))
        if "(" not in expression and ")" not in expression
        else False
    )


def runtime_names(packages: list[dict]) -> set[str]:
    """Collect runtime names across all platforms represented by the lock."""
    by_name = {p["name"]: p for p in packages}
    root = next(p for p in packages if p["source"].get("editable") == ".")
    pending = [d["name"] for d in root.get("dependencies", [])]
    names = set()
    while pending:
        name = pending.pop()
        if name not in names:
            names.add(name)
            pending.extend(d["name"] for d in by_name[name].get("dependencies", []))
    return names


def is_public_release(package: dict) -> bool:
    return package["source"].get("registry", "").rstrip("/") == "https://pypi.org/simple"


def release(package: dict) -> tuple[str, str, str, list[str]]:
    name, version = package["name"], package["version"]
    # Only public dependency coordinates leave the checkout.
    if not is_public_release(package):
        return name, version, "Unreviewed source", []
    with urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
        document = json.load(response)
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


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    with (root / "uv.lock").open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    runtime = runtime_names(packages)
    dependencies = [p for p in packages if p["source"].get("editable") != "."]
    public = {(p["name"], p["version"]) for p in dependencies if is_public_release(p)}
    lines = [
        "# Third-party dependencies",
        "",
        "Generated from `uv.lock` by `python tools/review_dependencies.py`. Each link opens the exact",
        "public release. The review covers all locked platforms and includes build and development tools.",
        "Older releases use the licence text distributed in the wheel where SPDX metadata is unavailable.",
        "",
        "| Distribution | Version | Licence | Used by |",
        "|---|---|---|---|",
    ]
    problems = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, version, expression, advisories in sorted(pool.map(release, dependencies)):
            scope = "Runtime" if name in runtime else "Build / development"
            label = (
                f"[{name}](https://pypi.org/project/{name}/{version}/)"
                if (name, version) in public
                else name
            )
            lines.append(f"| {label} | {version} | {expression} | {scope} |")
            if not permitted(expression):
                problems.append(
                    f"{name} {version}: {expression} requires licence review ({scope})."
                )
            problems.extend(f"{name} {version}: open advisory {item}." for item in advisories)
    path = root / "docs/development/third-party.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(dependencies)} locked dependencies to docs/development/third-party.md.")
    for problem in problems:
        print(problem, file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
