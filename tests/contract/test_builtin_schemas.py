"""Every entry in the shipped schema digest record receives its actual full check."""

import json
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue
from eaief.model.payloads import DIALECT, _verify_packaged, registered_builtins

pytestmark = pytest.mark.contract


def test_shipped_schema_digests_and_full_validation():
    schemas = registered_builtins()
    record = json.loads(
        files("eaief.model").joinpath("data", "payload_schema_digests.json").read_bytes()
    )
    assert len(schemas) == len(record) == len(dict(schemas))
    assert set(record) == {name for name, _ in schemas}
    for name, schema in schemas:
        document = schema.unpack()
        assert record[name] == digest(document), name
        assert document.get("$schema", DIALECT) == DIALECT, name
        Draft202012Validator.check_schema(document)


@pytest.mark.parametrize("damage", ["missing", "wrong"])
def test_unverified_packaged_content_is_refused(damage):
    schemas = registered_builtins()
    record = {name: digest(schema.unpack()) for name, schema in schemas}
    assert _verify_packaged(schemas, record) == dict(schemas)
    first = schemas[0][0]
    if damage == "missing":
        del record[first]
    else:
        record[first] = "sha256:" + "0" * 64
    with pytest.raises(InvalidValue, match="recorded digests"):
        _verify_packaged(schemas, record)
