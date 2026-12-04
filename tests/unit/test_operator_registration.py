"""Check the operator's local registration steps before storage is opened."""

import hashlib
import json
from unittest.mock import Mock

import pytest

from eaief.adapters.storage import operations
from eaief.engine import prepare_key_json, recover_administrator
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import IdGenerator, parse_id

pytestmark = pytest.mark.unit


@pytest.fixture
def store_opener(monkeypatch):
    opener = Mock(side_effect=AssertionError("Unexpected operator store open"))
    monkeypatch.setattr(operations, "operator_store", opener)
    return opener


def test_prepare_key_json_generates_distinct_local_credentials(store_opener):
    first, second = json.loads(prepare_key_json()), json.loads(prepare_key_json())
    for document in (first, second):
        assert set(document) == {"identifier", "key", "verifier"}
        identifier = document["identifier"]
        assert parse_id(identifier, expected_prefix="key").version == 7
        assert document["key"].startswith(identifier + ".")
        assert document["verifier"] == hashlib.sha256(document["key"].encode()).hexdigest()
    assert first["identifier"] != second["identifier"]
    assert first["key"].split(".", 1)[1] != second["key"].split(".", 1)[1]
    store_opener.assert_not_called()


@pytest.mark.parametrize(
    ("key_id", "verifier"),
    [
        pytest.param("key_01900000-0000-7000-8000-000000000001", None, id="identifier-only"),
        pytest.param(None, "a" * 64, id="verifier-only"),
    ],
)
def test_recovery_refuses_half_registration_before_opening_store(store_opener, key_id, verifier):
    ids = IdGenerator(SystemClock())
    with pytest.raises(InvalidValue, match="Supply both the key identifier and its verifier"):
        recover_administrator(
            database="workshop.sqlite",
            tenant=ids.new("ten"),
            principal=ids.new("pri"),
            name="Recovery curator",
            request_id=ids.new("req"),
            revision=None,
            role=None,
            key_id=key_id,
            verifier=verifier,
        )
    store_opener.assert_not_called()
