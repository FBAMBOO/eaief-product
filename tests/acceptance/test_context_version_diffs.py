"""The stored comparison accounts for every old and new position exactly once."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from eaief.kernel.refs import Ref
from eaief.ports.context_storage import StoredSegment
from eaief.ports.source_manifest import byte_address
from eaief.services.context.differences import classify
from tests.acceptance.test_context_rendering import item
from tests.oracles.context_versions import positions
from tests.retrieval.examples import identifier

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08")]
KINDS = ("retention", "replacement", "invalidation", "removal", "addition")


def compare(labels, left, right):
    def segment(n, revision):
        text = f"Recorded finding {n}, edition {revision}."
        value = item(text, n + 1, pin=labels[n] == "invalidation")
        # More than one segment can share a single evidence revision.
        ref = Ref("evidence", identifier("evd", 1 + n // 3), revision, value.evidence.tenant)
        obj = Ref("information", identifier("obj", 1 + n // 3), revision, ref.tenant)
        value = type(value)(**(value.model_dump() | {"object_ref": obj, "evidence": ref}))
        return StoredSegment(ref, obj, value.locator, byte_address(text.encode()), value)

    older = tuple(segment(n, 1) for n in left)
    newer = tuple(segment(n, 2 if labels[n] == "replacement" else 1) for n in right)
    invalid = {i: "withdrawn" for i, n in enumerate(left) if labels[n] == "invalidation"}
    omitted = {
        (older[i].evidence, older[i].locator): "budget"
        for i, n in enumerate(left)
        if labels[n] == "removal"
    }
    result = classify(older, newer, invalid, omitted)
    assert [(c.kind, c.before, c.after) for c in result] == positions(labels, left, right)
    assert sorted(c.before for c in result if c.before is not None) == list(range(len(left)))
    assert sorted(c.after for c in result if c.after is not None) == list(range(len(right)))
    assert all(c.reason == "withdrawn" for c in result if c.kind == "invalidation")
    assert all(c.reason == "budget" for c in result if c.kind == "removal")
    return result


@pytest.mark.case("five-way-partition-by-construction")
@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(KINDS), max_size=18), st.data())
def test_construction_labels_partition_both_versions(labels, data):
    left = data.draw(st.permutations([i for i, k in enumerate(labels) if k != "addition"]))
    right = data.draw(
        st.permutations(
            [i for i, k in enumerate(labels) if k in ("retention", "replacement", "addition")]
        )
    )
    compare(labels, left, right)


@pytest.mark.case("named-version-diffs")
@pytest.mark.parametrize(
    ("labels", "left", "right"),
    [
        ((), (), ()),
        (("replacement", "replacement"), (0, 1), (0, 1)),
        (("invalidation", "retention"), (0, 1), (1,)),
        (("retention", "retention"), (0, 1), (1, 0)),
        (("removal", "addition"), (0,), (1,)),
    ],
    ids=["empty", "full-replacement", "invalid-pin", "reordering", "drop-and-add"],
)
def test_named_comparisons(labels, left, right):
    compare(labels, left, right)
