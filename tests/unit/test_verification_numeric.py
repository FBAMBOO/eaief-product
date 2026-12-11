"""Exact operations and registered tolerances are measured without a provider or database."""

from fractions import Fraction
from types import SimpleNamespace

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import CitedValue, NumericRule, Proposition
from eaief.services.verification.numeric import compute, rational, recompute

pytestmark = [
    pytest.mark.unit,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("exact-verifier-arithmetic"),
]


def test_numeric_rule_validates_dependent_fields():
    exact = dict(
        operations=("sum", "mean"),
        operands=("/first", "/second"),
        unit="/unit",
        rounding="exact",
        tolerance="0.001",
    )
    assert NumericRule.model_validate(exact).places is None
    assert NumericRule.model_validate(exact | {"rounding": "half_even", "places": 2}).places == 2
    for changes in (
        {"places": 2},
        {"rounding": "half_even"},
        {"operands": ("/first", "/first")},
        {"unit": "/first"},
        {"operations": ("sum", "sum")},
    ):
        with pytest.raises(InvalidValue):
            NumericRule.model_validate(exact | changes)


def test_closed_operations_and_unavailable_operands():
    numbers = (Fraction(1, 3), Fraction(2, 5))
    assert [
        compute(name, numbers) for name in ("sum", "difference", "product", "quotient", "mean")
    ] == [Fraction(11, 15), Fraction(-1, 15), Fraction(2, 15), Fraction(5, 6), Fraction(11, 30)]
    for name, args in (
        ("sum", ()),
        ("quotient", (1,)),
        ("percent", numbers),
        ("difference", (1, 2, 3)),
    ):
        with pytest.raises(ValueError):
            compute(name, args)
    for invalid in (True, None, "NaN", "1/3", {}, " 1"):
        with pytest.raises(ValueError):
            rational(invalid)
    assert rational("-0.125") == Fraction(-1, 8)


def test_tolerance_is_pinned_to_the_records_and_precision_is_exact():
    record = Ref("evidence", "evd_00000000-0000-7000-8000-000000000001", 1, "workshop")
    selector = "/conclusion/reading"
    operand = CitedValue(evidence=record, pointer=selector)

    def assess(
        value,
        tolerance,
        *,
        operation="sum",
        reading="0.1000000000000000000001",
        unit="metre",
        operands=(operand,),
    ):
        rule = NumericRule(
            operations=("sum", "quotient"),
            operands=("/record" + selector,),
            unit="/record/conclusion/unit",
            rounding="exact",
            tolerance=tolerance,
        )
        witness = SimpleNamespace(
            captured=True,
            pointer="/conclusion",
            value={"reading": reading, "unit": unit},
            format=SimpleNamespace(numeric=rule),
        )
        return recompute(
            Proposition(
                kind="numeric", value=value, unit="metre", operation=operation, operands=operands
            ),
            {record: witness},
        )

    assert assess("0.1", "0").outcome == "contradicted"
    assert assess("0.1", "0.0000000000000000000001").outcome == "supported"
    assert assess("0.1", "0", unit="inch").code == "unit_mismatch"
    assert assess("0.1", "0", operation="sqrt").code == "unregistered_operation"
    assert assess("0.1", "0", operands=()).code == "operand_unavailable"
    assert (
        assess("0.1", "0", operation="quotient", reading=0, operands=(operand, operand)).code
        == "invalid_computation"
    )
