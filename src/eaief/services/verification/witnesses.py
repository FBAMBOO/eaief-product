"""Resolve immutable package members under present access and the task's two time points."""

import json
from dataclasses import dataclass
from datetime import datetime

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import Claim, ContextPackage, Evidence, RecordFormat, Requirement
from eaief.ports import SecurityUnit
from eaief.services.catalog import Catalogue
from eaief.services.catalog.witnesses import authorized
from eaief.services.requirements.evidence import has_conclusion
from eaief.services.retrieval.citations import evidence_segments

from .formats import project, tokens


def same_subjects(left: tuple[str, ...], right: tuple[str, ...], *, ordered: bool) -> bool:
    return left == right if ordered else sorted(left) == sorted(right)


@dataclass(frozen=True)
class Witness:
    reference: Ref
    evidence: Evidence
    subjects: tuple[str, ...]
    type_id: str
    type_revision: int
    value: JsonValue
    pointer: str
    ordered: bool
    fits: bool
    final: bool
    source_authorized: bool
    captured: bool
    format: RecordFormat | None = None
    location: str = ""
    standing: tuple[str, ...] = ()

    def identity(self, claim: Claim) -> bool:
        subjects = same_subjects(self.subjects, claim.subjects, ordered=self.ordered)
        return subjects and self.evidence.predicate == claim.predicate

    def authority(self, requirement: Requirement | None) -> bool:
        if requirement is None or requirement.selector is None or not self.source_authorized:
            return False
        wanted = requirement.evidence_rule.authority
        return (
            (self.type_id, self.type_revision)
            == (requirement.selector.type_id, requirement.selector.type_revision)
            and self.evidence.authority.domain == wanted.domain
            and set(self.subjects) <= set(wanted.subjects)
            and self.evidence.predicate in wanted.predicates
        )

    def cites_value(self, claim: Claim) -> bool:
        spans = [c for c in claim.source_spans if c.evidence == self.reference]
        if claim.proposition and claim.proposition.kind in ("numeric", "entailment"):
            root = tokens(self.pointer)
            try:
                return all(tokens(c.pointer)[: len(root)] == root for c in spans)
            except InvalidValue:
                return False
        return all(c.pointer == self.pointer for c in spans)


async def read_witnesses(
    ctx: RequestContext,
    unit: SecurityUnit,
    catalogue: Catalogue,
    package: ContextPackage,
    formats: tuple[RecordFormat, ...],
    at: datetime,
    known: datetime,
) -> dict[Ref, Witness]:
    refs = {i.evidence for i in package.items}
    result = {}
    for ref in sorted(refs, key=lambda r: (r.id, r.revision)):
        try:
            segments = await evidence_segments(unit, ctx, ref, at, known)
            member = await catalogue.verification_member(ctx, unit, ref, known)
        except MissingRecord:
            continue
        row = segments.witness.evidence
        binding = member.binding
        raw_roles = member.fields.unpack().get(binding.subjects)
        if not isinstance(raw_roles, list) or not all(isinstance(s, str) for s in raw_roles):
            continue
        roles = tuple(s for s in raw_roles if isinstance(s, str))
        configured = next(
            (
                f
                for f in formats
                if (f.type_id, f.type_version, f.type_revision)
                == (binding.type_key.name, binding.type_key.version, member.definition.revision)
            ),
            None,
        )
        value = json.loads(row.conclusion)
        pointer = "/" + binding.conclusion
        fits = False
        if configured:
            try:
                projected = project(configured, member.fields, member.authority, row.validity)
                path = tokens(configured.conclusion)
                if (
                    projected.subjects == roles
                    and projected.predicate == row.predicate
                    and projected.status == row.record_status
                    and projected.authority == row.authority
                    and projected.validity == row.validity
                    and path[:2] == ("record", binding.conclusion)
                ):
                    value = projected.conclusion
                    pointer = configured.conclusion[len("/record") :]
                    fits = True
            except InvalidValue:
                pass
        locator = segments.witness.locator + pointer[len("/" + binding.conclusion) :]
        needed = {
            (s.locator, s.text)
            for s in segments.items
            if s.locator == locator or (s.locator or "").startswith(locator + "/")
        }
        included = {(i.locator, i.text) for i in package.items if i.evidence == ref}
        result[ref] = Witness(
            ref,
            row,
            roles,
            binding.type_key.name,
            member.definition.revision,
            value,
            pointer,
            configured.ordered if configured else True,
            fits,
            row.is_final and segments.standing == (row.record_status,),
            authorized(row) and row.authority == member.authority,
            bool(needed) and needed <= included,
            configured,
            locator,
            segments.standing,
        )
    return result


def conflicting(claim: Claim, witnesses: tuple[Witness, ...]) -> tuple[Ref, ...]:
    """Compare an asserted record with each eligible final, including a sole contrary final."""
    values = [(w, canonical_json(w.value)) for w in witnesses if has_conclusion(w.value)]
    if claim.proposition is not None and claim.proposition.kind == "record":
        expected = canonical_json(claim.proposition.value)
        return tuple(w.reference for w, value in values if w.fits and value != expected)
    if len({value for _, value in values}) > 1:
        return tuple(w.reference for w, _ in values)
    return ()
