"""Closed, tenant-configured voting rules and digest-bound policy obligations."""

from datetime import UTC, datetime

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.services.approvals.policies import ApprovalPolicy

pytestmark = pytest.mark.unit


@pytest.fixture
def document():
    return {
        "eligible_principals": ["pri_01900000-0000-7000-8000-000000000001"],
        "quorum": 1,
        "separation_of_duties": "exclude_requester",
        "lifetime_seconds": 30,
        "rejection_ends_request": False,
        "reapprove_on_resume": True,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"quorum": 0},
        {"quorum": 2},
        {"quorum": True},
        {"eligible_principals": []},
        {"eligible_principals": ["unregistered-name"]},
        {"lifetime_seconds": 0},
        {"separation_of_duties": "allow_requester"},
        {"rejection_ends_request": 1},
        {"reapprove_on_resume": "false"},
        {"execute": "example.call"},
    ],
)
def test_invalid_policy_fields_refuse(document, changes):
    with pytest.raises(InvalidValue):
        ApprovalPolicy.model_validate_json(canonical_json(document | changes))


def test_distinct_approvers_and_representable_expiry(document):
    eligible = document["eligible_principals"]
    with pytest.raises(InvalidValue):
        ApprovalPolicy.model_validate_json(
            canonical_json(document | {"eligible_principals": eligible * 2})
        )
    policy = ApprovalPolicy.model_validate_json(canonical_json(document))
    with pytest.raises(InvalidValue):
        policy.electorate(eligible[0])
    assert policy.electorate("another requester") == tuple(eligible)
    with pytest.raises(InvalidValue):
        policy.expiry(datetime.max.replace(tzinfo=UTC))
