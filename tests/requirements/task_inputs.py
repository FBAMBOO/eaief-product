"""Store the same task-bound original that production specification intake registers."""

from eaief.model import OriginalPrompt
from eaief.ports import transaction
from eaief.services.requirements.task_inputs import bind_prompt
from tests.requirements.examples import meta


async def stored_prompt(world, task, text):
    prompt = OriginalPrompt(**meta(world, "prm"), text=text)
    async with transaction(world.database.store, world.ctx) as unit:
        return await bind_prompt(unit, world.ctx, task, prompt)
