"""Closed, nonsecret refusal reasons that an ingestion run can distinguish from transport faults."""

from enum import StrEnum

from .errors import ConfigurationError, DeliveryFailed, InvalidValue


class SourceRule(StrEnum):
    MAX_RECORDS = "source.budget.max_records"
    MAX_SNAPSHOT_BYTES = "source.budget.max_snapshot_bytes"
    MAX_PAGES = "source.budget.max_pages"
    IDENTITY = "source.record.identity"
    LOCATOR = "source.locator.scope"
    AUTHORITY = "source.authority.assignment"
    HOST = "source.destination.host"
    SCHEME = "source.destination.scheme"
    ADDRESS = "source.destination.address"
    REDIRECT = "source.destination.redirect"
    URL = "source.destination.url"


class SourceRefused(InvalidValue):
    """Refuse a source observation with a fixed rule suitable for the audit chain."""

    code = "source-refused"
    title = "Source observation refused"
    status = 403

    def __init__(self, rule: SourceRule) -> None:
        self.rule = SourceRule(rule)
        super().__init__("Source refused by " + self.rule.value + ".")


class ResponseBudgetExceeded(SourceRefused, DeliveryFailed):
    """A bounded response exceeded the body budget before the complete source page arrived."""

    code = "source-response-budget"
    title = "Source response exceeds the byte budget"


class DestinationRefused(SourceRefused, DeliveryFailed):
    """A destination policy refusal. Retrying the address is prohibited."""

    code = "destination-refused"
    title = "Source destination refused"


class InvalidDestination(DestinationRefused, ConfigurationError):
    """A refusal while validating the configured URL, before the first exchange."""

    code = "invalid-source-destination"
    title = "Invalid source destination"
    status = 400


def reject_authority(value: object) -> None:
    """Reject an explicit authority assignment in source metadata, including the reserved envelope."""
    from collections.abc import Mapping

    fields = (
        value if isinstance(value, Mapping) else vars(value) if hasattr(value, "__dict__") else {}
    )
    for key, item in fields.items():
        name = str(key).lower().replace("-", "_")
        if name in (
            "authority",
            "authority_scope",
            "classification_ceiling",
            "x_eaief_authority",
            "x_eaief_authority_scope",
            "x_eaief_classification_ceiling",
        ):
            raise SourceRefused(SourceRule.AUTHORITY)
        if name in ("metadata", "$eaief") and isinstance(item, Mapping):
            if any(
                str(k).lower().replace("-", "_")
                in ("authority", "authority_scope", "classification_ceiling")
                for k in item
            ):
                raise SourceRefused(SourceRule.AUTHORITY)


class DocumentLimit(InvalidValue):
    """A parser stopped before delivering an incomplete or excessive document."""

    code = "document-limit"
    title = "Document refused"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__("Document refused by " + reason + ".")
