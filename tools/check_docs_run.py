"""Verify that the docs job actually executed its binary parser controls."""

import sys
from pathlib import Path
from xml.etree import ElementTree

FORMATS = ("pdf", "docx", "xlsx", "pptx")
REQUIRED = {
    f"{test}[{name}]"
    for name in FORMATS
    for test in (
        "test_registered_parser_matches_original_and_recovers",
        "test_binary_locators_round_trip",
    )
}


def check(path: Path) -> int:
    """Require all optional format witnesses and a clean result for each collected case."""
    cases = ElementTree.parse(path).findall(".//testcase")
    missing = REQUIRED - {case.attrib["name"] for case in cases}
    if missing:
        raise ValueError(f"Missing document parser cases: {sorted(missing)}")
    for case in cases:
        if any(case.find(status) is not None for status in ("skipped", "failure", "error")):
            raise ValueError(f"Unsuccessful document parser case: {case.attrib['name']}")
    return len(cases)


if __name__ == "__main__":
    print(f"Verified {check(Path(sys.argv[1]))} executed parser cases.")
