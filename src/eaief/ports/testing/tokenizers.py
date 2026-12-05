"""Independent examples for the local tokenizer port."""

from dataclasses import dataclass

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.model.tasks import TokenUsage
from eaief.ports.adapters import Tokenizer


@dataclass(frozen=True)
class TokenizerExample:
    """Supply nonempty text, its expected measurement, and a smaller budget with its prefix."""

    text: str
    usage: TokenUsage
    maximum: int
    prefix: str | None


async def check_tokenizer(
    adapter: Tokenizer, context: RequestContext, example: TokenizerExample
) -> None:
    """Check labels, refusal, exact prefixes and recovery. Raise InvalidValue on a mismatch."""
    text, usage, maximum, prefix = example.text, example.usage, example.maximum, example.prefix
    if not text or type(maximum) is not int or maximum <= 0:
        raise InvalidValue("Supply nonempty text and a positive truncation budget.")
    if usage.basis == "estimated":
        if not usage.estimator or usage.count is None or maximum >= usage.count:
            raise InvalidValue("Supply a named estimate greater than the truncation budget.")
        if prefix is None or prefix == text or not text.startswith(prefix):
            raise InvalidValue("Supply an independently known proper prefix.")
    elif usage.basis != "unknown" or prefix is not None:
        raise InvalidValue("A local count must be a named estimate or explicitly unknown.")

    if await adapter.count(context, text) != usage:
        raise InvalidValue("The token count, basis or estimator differs from the example.")
    try:
        await adapter.truncate(context, text, -1)
    except InvalidValue:
        pass
    else:
        raise InvalidValue("The tokenizer accepted a negative budget.")
    if await adapter.truncate(context, text, 0) != "":
        raise InvalidValue("The tokenizer delivered text for a zero budget.")

    if prefix is None:
        try:
            await adapter.truncate(context, text, maximum)
        except InvalidValue:
            pass
        else:
            raise InvalidValue("The tokenizer claimed a bound with no counting method.")
    else:
        if await adapter.truncate(context, text, maximum) != prefix:
            raise InvalidValue("The delivered prefix differs from the independent example.")
        count = await adapter.count(context, prefix)
        if count.basis != usage.basis or count.estimator != usage.estimator:
            raise InvalidValue("The prefix changed the measurement basis or estimator.")
        if count.count is None or count.count > maximum:
            raise InvalidValue("The delivered prefix exceeds the budget.")
        if usage.count is not None and await adapter.truncate(context, text, usage.count) != text:
            raise InvalidValue("Truncation changed text that already fit its budget.")
    if await adapter.count(context, text) != usage:
        raise InvalidValue("The tokenizer changed its measurement after a refusal or truncation.")
