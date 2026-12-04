"""Check a section 6 report against the manual, expected criteria and collected pytest node IDs."""

import re
import sys
from pathlib import Path

NODE_ID = re.compile(r"`(tests/[^`\n]+::[^`\n]+)`")
MANUAL = Path(__file__).resolve().parents[1] / "docs/development/development-manual.md"


def verify(body: str, nodes: set[str], criteria: list[str]) -> None:
    """Refuse a missing section, duplicate criterion or uncollected test reference."""
    template = (
        MANUAL.read_text(encoding="utf-8").split("## 6. Execution report", 1)[1].split("```")[1]
    )
    required = [
        re.split(r" {2,}", line)[0].strip()
        for line in template.splitlines()
        if line.startswith("## ")
    ]
    headings = [line for line in body.splitlines() if line.startswith("## ")]
    if [line for line in headings if line in required] != required:
        raise ValueError("Missing, duplicated or out-of-order execution report section.")
    rows = {}
    for line in body.splitlines():
        if row := re.match(r"^\|\s*([ACKT]\d+)\s*\|", line):
            name = row[1]
            tests = NODE_ID.findall(line)
            if name in rows or not tests or set(tests) - nodes:
                raise ValueError(f"Duplicate criterion or missing/uncollected test for {name}.")
            rows[name] = tests
    if set(rows) != set(criteria):
        raise ValueError("The criterion rows do not match the assignment.")
    for node in NODE_ID.findall(body):
        if node not in nodes:
            raise ValueError(f"Uncollected test: {node}")


if __name__ == "__main__":
    report, collected, *expected = sys.argv[1:]
    verify(
        Path(report).read_text(encoding="utf-8"),
        set(Path(collected).read_text(encoding="utf-8").splitlines()),
        expected,
    )
    print(
        f"Verified the section 6 headings, all {len(expected)} criterion rows and their exact test IDs."
    )
