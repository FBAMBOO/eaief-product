"""Read a scoped scalar quantity from an approved register's declarative value records."""
from decimal import Decimal
import re


def read_register_quantity(service, reference, field, unit):
    """Read the register through the service's authorized product entry point."""
    return service.read_register_quantity(reference, field, unit)


def _resolve_register_quantity(grant, packet, field, unit):
    """Return one exact value with its source witnesses, or withhold ambiguous or unsupported statements.
    This register format declares "The <field> is <decimal> <unit> for <scope>." in its value record.
    Plans, ranges, qualifications and approximate amounts need a different source schema.
    """
    if not all(isinstance(v,str) and v.strip()==v and 0<len(v)<=256 for v in (field,unit)):
        raise ValueError("A register field and unit are required")
    requested={"field":field,"unit":unit}
    if "register_quantity" in grant:
        matches=grant["register_quantity"]==requested
    else:
        matches=grant["question"]==f"Which {field} applies to {grant['scope']} now, in {unit}?"
    if not matches:
        return dict(state="unresolved",reason="quantity outside the approved task")
    values={}
    for doc in packet["documents"]:
        if doc["kind"]!="value" or doc["unit"]!=unit:
            continue
        # Require the complete scoped assertion. Qualifiers or extra statements invalidate this reading.
        pattern=(r"The "+re.escape(field)+r" is (-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?) "
                 +re.escape(unit)+r" for "+re.escape(doc["scope"])+r"\.")
        match=re.fullmatch(pattern,doc["text"])
        if not match:
            return dict(state="unresolved",reason="unsupported scoped value statement")
        number=Decimal(match[1])
        values.setdefault(number,[]).append(dict(source=doc["source_ref"],evidence=doc["evidence_ref"]))
    if len(values)!=1:
        return dict(state="unresolved",reason="missing or conflicting scoped quantity")
    value,witnesses=next(iter(values.items()))
    return dict(state="cited",value=str(value),unit=unit,field=field,witnesses=witnesses,context=packet["semantic_sha256"])
