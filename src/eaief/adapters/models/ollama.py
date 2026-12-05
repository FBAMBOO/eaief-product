"""Check the observable native text request against the caller's input, including on replay."""

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json


def matches_request(logical: JsonValue, native: JsonValue) -> bool:
    """Only the SDK constructs the wire. Refuse changes to text, schema, tools or stream mode."""
    if not isinstance(logical, dict) or not isinstance(native, dict):
        return False
    messages = logical.get("messages")
    if not isinstance(messages, list) or not all(isinstance(item, dict) for item in messages):
        return False
    expected: dict[str, JsonValue] = {
        "model": logical.get("model"),
        "messages": [dict(item, images=[]) for item in messages if isinstance(item, dict)],
        "options": {},
        "stream": logical.get("stream", False),
    }
    if "tools" in logical:
        expected["tools"] = logical["tools"]
    if isinstance(fmt := logical.get("response_format"), dict):
        schema = fmt.get("json_schema")
        if not isinstance(schema, dict) or "schema" not in schema:
            return False
        expected["format"] = schema["schema"]
    return canonical_json(expected) == canonical_json(native)
