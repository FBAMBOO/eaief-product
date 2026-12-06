"""Store the witness-bearing report shape written before issue 58 was corrected."""

from eaief.model import Evidence, GatePublication, RequirementAssessment, SufficiencyReport
from eaief.ports import transaction
from eaief.services.requirements.publication import publish_gate
from eaief.services.requirements.store import reference
from tests.requirements.examples import meta


async def publish_blank_report(w, catalogue, command, specification, profile, member):
    """Publish a prior report naming the exact derived evidence, including a blank conclusion."""
    now = w.database.clock.now()
    result = await catalogue.resolve(specification.subjects, member.selector.predicate, now, now)
    (ref,) = result.witnesses
    async with transaction(w.database.store, w.ctx, False) as unit:
        row = await (await unit.repository(Evidence)).get(ref)
    hard = member.priority == "required"
    report = SufficiencyReport(
        **meta(w, "suf"),
        task=command.task,
        stage=command.stage,
        profile=reference(profile),
        decision="ready" if hard else "not_applicable",
        gaps=(),
        conditions=(),
        evidence=(ref,),
        assessments=(
            RequirementAssessment(
                requirement=reference(member),
                state="satisfied",
                hard=hard,
                subjects=specification.subjects,
                evidence=(ref,),
                conclusions=(row.conclusion,),
            ),
        ),
    )
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(SufficiencyReport)).append(report, 0)
        await publish_gate(
            unit,
            command.task,
            command.stage,
            GatePublication(
                report=reference(report),
                specification=reference(specification),
                as_of=now,
                known_at=now,
                condition_details=(),
            ),
        )
    return report
