"""Check the row index independently on literal, nested, multi-source, and budget boundary inputs."""
from itertools import permutations
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from line_index_041 import index_records
from line_index_projection_041 import project
from verify_system_reuse import ROOT, ref
from verify_system_root_causes_025 import immutable

AREA = ROOT / "evidence/system-revision/005/remediation-041"
PREFIX = "Source row index (literal co-occurrence only): "
LEFT, RIGHT = "coil-R7", "map-B4"
QUESTION = f"Which approved crosswalk concerns {LEFT} and {RIGHT}?"


def source(lines):
    return json.dumps({"text": "\n".join(lines), "scope": "synthetic", "root": "unit/04"})


def record(label, value):
    return label + " " + json.dumps(value)


def verify():
    expected = {}
    for direction in permutations((LEFT, RIGHT)):
        for key, body, hit in (
            ("shared-list", {"ids": list(direction)}, True),
            ("sibling-fields", dict(zip(("first", "second"), direction)), True),
            ("one-half", {"first": direction[0], "second": "coil-Z8"}, False),
            ("separate-objects", {"rows": [{"id": direction[0]}, {"id": direction[1]}]}, False),
            ("separate-arrays", {"rows": [[direction[0]], [direction[1]]]}, False),
            ("different-case", {"ids": [direction[0].swapcase(), direction[1]]}, False),
            ("prose-mention", {"note": " vs ".join(direction)}, False),
        ):
            doc = source(["Cover", record("Working note", {"ids": list(direction)}),
                          record("Approved crosswalk", body)])
            index = index_records(QUESTION, [doc])
            rows = json.loads(index.removeprefix(PREFIX))
            assert rows == [dict(document=1, label="Approved crosswalk", labeled=1,
                                 matched_lines=[3] if hit else [])]
            expected[key + "/" + direction[0]] = rows
    queries = [source([record("Approved crosswalk", {"ids": [k]})]) for k in (LEFT, RIGHT)]
    rows = json.loads(index_records(QUESTION, queries).removeprefix(PREFIX))
    assert [r["document"] for r in rows] == [1, 2] and all(r["matched_lines"] == [] for r in rows)
    per_document = [source([record("Approved crosswalk", {"ids": [LEFT, RIGHT]})])]
    assert not index_records("Where is the approved crosswalk?", per_document)
    assert not index_records(QUESTION, [source(["only an observation"])])
    assert not index_records(QUESTION, [source([record("Unapproved crosswalk", {"ids": [LEFT, RIGHT]})])])
    assert not index_records(QUESTION, [source(["Approved crosswalk {draft"])])

    original = "resources and question\nOptions:\nA, B, C"
    options = ["A", "B", "C"]
    def render(*_):
        return original, {"layout": "full"}
    def tokenize(text):
        return text.encode()
    args = (render, index_records, QUESTION, per_document, options, tokenize)
    indexed, metadata = project(*args, 1022)
    augmented = original.replace("\nOptions:\n", "\n" + index_records(QUESTION, per_document) + "\nOptions:\n")
    assert indexed == augmented and metadata["line_index_tokens"] == len(tokenize(augmented))
    assert project(*args, len(tokenize(augmented))) == (indexed, metadata)
    assert project(*args, len(tokenize(augmented)) - 1) == render()
    return immutable(AREA / "row-index/structural-review.json", dict(program=ref(Path(__file__).resolve()),
        production_projection=ref(ROOT / "ops/line_index_projection_041.py"), index=ref(ROOT / "ops/line_index_041.py"),
        matched=expected, separate_documents=rows, ordinary_prompt=original, augmented_prompt=augmented,
        exact_fit=len(tokenize(augmented)), fallback_one_below=True,
        scope="Literal structured co-occurrence on source text already delivered. An index is not a verified relationship. Budget mechanics here use a byte counter; native qualification uses the registered model tokenizer."))


if __name__ == "__main__":
    print(verify())
