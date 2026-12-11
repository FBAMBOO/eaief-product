"""Account for every answer part. Verifier suggestions cannot set materiality or source identity."""

from dataclasses import dataclass

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.model import AnswerSpan, CheckReason, Claim, ContextPackage, Proposition
from eaief.model.verification import blank_output

from .answers import AnswerPart, DeclaredClaim, parse_answer, text_origin
from .verifiers import InstalledVerifier, reason


@dataclass(frozen=True)
class Extracted:
    span: AnswerSpan
    declared: DeclaredClaim | None
    reasons: tuple[CheckReason, ...] = ()


def unknown(span: AnswerSpan, code: str) -> Extracted:
    return Extracted(span, None, (reason("execution", code),))


def recover(claim: Claim) -> DeclaredClaim:
    prop = claim.proposition
    if not isinstance(prop, Proposition) or prop.kind == "opaque":
        raise InvalidValue("Extraction requires a typed claim.")
    if set(claim.citations) != {c.evidence for c in claim.source_spans}:
        raise InvalidValue("Extraction requires a selector for each citation.")
    wire: dict[str, JsonValue] = {
        "kind": prop.kind,
        "value": prop.value,
        "subjects": list(claim.subjects),
        "predicate": claim.predicate,
        "citations": [c.model_dump(mode="json") for c in claim.source_spans],
    }
    if prop.kind == "abstention" and claim.cited_gap is not None:
        from dataclasses import asdict

        wire["gap"] = asdict(claim.cited_gap)
    if prop.kind == "numeric":
        wire.update(
            operation=prop.operation,
            operands=[v.model_dump(mode="json") for v in prop.operands],
            unit=prop.unit,
        )
    return DeclaredClaim.model_validate_json(canonical_json(wire))


async def _extract(
    ctx: RequestContext,
    part: AnswerPart,
    raw: bytes,
    package: ContextPackage,
    plugins: tuple[InstalledVerifier, ...],
) -> tuple[Extracted, ...]:
    text = part.text.encode()
    suggestions: dict[tuple[int, int, bytes], DeclaredClaim] = {}
    failed = False
    for plugin in plugins:
        try:
            with anyio.fail_after(plugin.timeout):
                proposals = await plugin.plugin.extract(ctx, part.text, package)
            if not isinstance(proposals, tuple):
                raise InvalidValue("Invalid extraction.")
            for proposal in proposals:
                if (
                    not isinstance(proposal, Claim)
                    or proposal.tenant != ctx.tenant
                    or proposal.span is None
                ):
                    raise InvalidValue("Extraction has no bound span.")
                start, end = proposal.span.start, proposal.span.end
                if end > len(text) or start >= end:
                    raise InvalidValue("Invalid extraction span.")
                text[:start].decode()
                text[start:end].decode()
                declared = recover(proposal)
                suggestions[start, end, canonical_json(declared.model_dump(mode="json"))] = declared
        except Exception:
            failed = True
    if not suggestions:
        return (unknown(part.span, "extraction_failure" if failed else "unrecognised_part"),)
    if len(suggestions) == 1:
        (start, end, _), declared = next(iter(suggestions.items()))
        if start == 0 and end == len(text) and not failed:
            return (Extracted(part.span, declared),)
    origin = text_origin(raw, part)
    if origin is None:
        return (unknown(part.span, "ambiguous_extraction_span"),)
    remaining = 0
    parts = []
    for (start, end, _), declared in sorted(suggestions.items()):
        if start < remaining:
            return (unknown(part.span, "overlapping_extraction"),)
        if not blank_output(text[remaining:start].decode()):
            parts.append(
                unknown(AnswerSpan(start=origin + remaining, end=origin + start), "unclaimed_text")
            )
        parts.append(Extracted(AnswerSpan(start=origin + start, end=origin + end), declared))
        remaining = end
    if not blank_output(text[remaining:].decode()):
        parts.append(
            unknown(AnswerSpan(start=origin + remaining, end=origin + len(text)), "unclaimed_text")
        )
    if failed:
        parts.append(unknown(part.span, "extraction_failure"))
    return tuple(parts)


async def extract(
    ctx: RequestContext,
    answer: str,
    package: ContextPackage | None,
    plugins: tuple[InstalledVerifier, ...],
) -> tuple[Extracted, ...]:
    parsed = parse_answer(answer)
    if not parsed.recognised:
        if (
            package is not None
            and not blank_output(answer)
            and not answer.lstrip().startswith(("{", "["))
        ):
            return await _extract(ctx, parsed.parts[0], answer.encode(), package, plugins)
        return (
            unknown(
                parsed.parts[0].span,
                "blank_model_output" if blank_output(answer) else "unknown_format",
            ),
        )
    result = []
    raw = answer.encode()
    for part in parsed.parts:
        if part.declaration is not None:
            result.append(Extracted(part.span, part.declaration))
        elif package is not None:
            result.extend(await _extract(ctx, part, raw, package, plugins))
        else:
            result.append(unknown(part.span, "package_unavailable"))
    return tuple(result)
