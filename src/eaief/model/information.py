"""Source authority, provenance, temporal validity and assertions about the world."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import ValidationInfo, model_validator

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref

from .base import Digest, Instant, Revision, Text, Value
from .payloads import TypedPayload
from .state_machines import SourceState


class EpistemicStatus(StrEnum):
    """How a statement is known."""

    OBSERVED = "observed"
    DERIVED = "derived"
    ASSERTED = "asserted"
    ASSUMED = "assumed"
    UNKNOWN = "unknown"
    CONFLICTING = "conflicting"


class LifecycleStatus(StrEnum):
    """Standing of a revision in its review and publication process."""

    RAW = "raw"
    CANDIDATE = "candidate"
    VERIFIED = "verified"
    ACCEPTED = "accepted"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    REVOKED = "revoked"


Classification = Literal["public", "internal", "confidential", "restricted"]


class AuthorityScope(Value):
    """Identify which subjects and predicates a source can attest in a named domain."""

    domain: Text
    subjects: tuple[Text, ...]
    predicates: tuple[Text, ...]


class SourceCapabilities(Value):
    """Operations offered by a connector and the consistency of its snapshots."""

    operations: tuple[Text, ...]
    consistency: Literal["transactional", "version_pinned", "watermark_only", "unversioned"]


class Source(Revision):
    """Register an assigned authority and classification ceiling for a connector."""

    prefix = "src"
    connector: Text
    authority: AuthorityScope
    classification_ceiling: Classification
    capabilities: SourceCapabilities
    state: SourceState
    configuration_ref: Ref | None = None
    secret_refs: tuple[Text, ...] = ()


class Snapshot(Revision):
    """Identify the source version observed at an instant."""

    prefix = "snp"
    source: Ref
    version: Text
    observed_at: Instant


class ChangeCursor(Revision):
    """Resume a source change feed from an opaque position."""

    prefix = "cur"
    source: Ref
    position: Text


class Tombstone(Revision):
    """Record a source deletion and its effective instant."""

    prefix = "tmb"
    source: Ref
    locator: Text
    deleted_at: Instant


class Provenance(Value):
    """Bind a source, snapshot, locator and access decision to the retrieved bytes."""

    source: Ref
    snapshot: Ref
    locator: Text
    content_digest: Digest
    retrieved_at: Instant
    access_decision: Ref


class Validity(Value):
    """Half-open world and system time intervals. Omitted upper bounds are open."""

    valid_from: Instant
    valid_until: Instant | None = None
    recorded_at: Instant
    superseded_at: Instant | None = None

    @model_validator(mode="after")
    def _intervals(self) -> Self:
        if (self.valid_until is not None and self.valid_until <= self.valid_from) or (
            self.superseded_at is not None and self.superseded_at <= self.recorded_at
        ):
            raise InvalidValue("Time intervals must end after they begin.")
        return self


class InformationObject(Revision):
    """An assertion whose content must satisfy the selected tenant-scoped type revision."""

    prefix = "obj"
    subjects: tuple[Text, ...]
    payload: TypedPayload
    provenance: Provenance
    classification: Classification
    acl: tuple[Text, ...]
    validity: Validity
    epistemic_status: EpistemicStatus
    lifecycle_status: LifecycleStatus

    @model_validator(mode="after")
    def _typed(self, info: ValidationInfo) -> Self:
        self.payload.validate_for(self.tenant, info)
        return self


class Relation(Revision):
    """Describe a directed relationship with its supporting evidence."""

    prefix = "rel"
    source: Ref
    predicate: Text
    target: Ref
    evidence: tuple[Ref, ...]


class Evidence(Revision):
    """A citable observation with authority, validity and record status."""

    prefix = "evd"
    object_ref: Ref
    subjects: tuple[Text, ...]
    predicate: Text
    conclusion: Text
    authority: AuthorityScope
    validity: Validity
    record_status: Literal["draft", "final", "withdrawn"]
    locator: Text


class Conflict(Revision):
    """Competing evidence about the same subject and predicate."""

    prefix = "cnf"
    subjects: tuple[Text, ...]
    predicate: Text
    witnesses: tuple[Ref, ...]
    status: Literal["open", "resolved"]
