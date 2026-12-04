"""Select an immutable scripted exchange by the exact canonical model request."""

from pydantic import Field

from eaief.kernel.canonical import digest
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.model import JsonObject, ModelRequest
from eaief.model.base import Value


class ScriptExchange(Value):
    request: ModelRequest
    steps: tuple[JsonObject, ...] = Field(min_length=1)


class ScriptRevision(Value):
    revision: int = Field(gt=0)
    exchanges: tuple[ScriptExchange, ...]


class ScriptedExchanges:
    """Index a versioned script once. A missing or ambiguous request has no default answer."""

    def __init__(self, script: ScriptRevision) -> None:
        self.revision = script.revision
        self._steps = {
            digest(entry.request.model_dump(mode="json")): entry.steps for entry in script.exchanges
        }
        if len(self._steps) != len(script.exchanges):
            raise ConfigurationError(
                "A canonical model request appears more than once in this script."
            )

    def match(self, request: ModelRequest) -> tuple[JsonObject, ...]:
        steps = self._steps.get(digest(request.model_dump(mode="json")))
        if steps is None:
            raise InvalidValue("The model request does not match a scripted exchange.")
        return steps
