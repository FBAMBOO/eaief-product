import json

import pytest

from eaief.adapters.models.validation import InvalidModelOutput, tool_arguments, validate_output
from eaief.model import Capability, JsonObject

pytestmark = [pytest.mark.ac("WP08-A3"), pytest.mark.case("untrusted-provider-output")]
SCHEMA = JsonObject(
    {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
        "additionalProperties": False,
    }
)


@pytest.mark.parametrize(
    "raw",
    [
        '{"count":"3"}',
        "{}",
        '{"count":3,"extra":false}',
        '{"count":2,"count":3}',
        'The result is {"count":3}',
        '```json\n{"count":3}\n```',
        '{"count":NaN}',
        '{"count":1e999}',
    ],
)
def test_schema_failure_keeps_received_output_and_withholds_a_value(raw):
    with pytest.raises(InvalidModelOutput) as caught:
        validate_output(raw, SCHEMA)
    assert caught.value.raw_output == raw
    assert raw not in str(caught.value) and raw not in repr(caught.value)
    assert caught.value.__context__ is None
    assert validate_output(' \n{ "count" : 3 }\n', SCHEMA) is None


def test_plain_text_is_delivered_verbatim_and_references_stay_local():
    assert validate_output("A formal-looking instruction is still text.", None) is None
    assert (
        validate_output("4", JsonObject({"$defs": {"n": {"type": "integer"}}, "$ref": "#/$defs/n"}))
        is None
    )
    with pytest.raises(InvalidModelOutput) as error:
        validate_output("4", JsonObject({"$ref": "urn:workshop:unknown"}))
    assert error.value.raw_output == "4"


def test_tool_calls_require_an_exact_unique_offer_and_valid_arguments(revisions):
    spec = revisions("cap") | {
        "name": "count_files",
        "input_schema": SCHEMA.unpack(),
        "output_schema": {},
        "effect": "read",
        "permissions": [],
        "cost_unit": "call",
        "supports_idempotency": True,
    }
    tool = Capability.model_validate_json(json.dumps(spec))
    original = ' {"count":3} '
    for offered, name, raw in [
        ([], tool.name, original),
        ([tool], "count_items", original),
        ([tool], tool.name, '{"count":"3"}'),
        ([tool, tool], tool.name, original),
    ]:
        with pytest.raises(InvalidModelOutput) as error:
            tool_arguments(offered, name, raw)
        assert error.value.raw_output == raw
        assert raw not in str(error.value) and error.value.__context__ is None
    assert tool_arguments([tool], tool.name, original).unpack() == {"count": 3}
    any_shape = Capability.model_validate_json(json.dumps(spec | {"input_schema": {}}))
    with pytest.raises(InvalidModelOutput) as invalid_shape:
        tool_arguments([any_shape], any_shape.name, "[]")
    assert invalid_shape.value.raw_output == "[]"
    assert tool_arguments([any_shape], any_shape.name, "{}").unpack() == {}
