"""Local text accounting and prefix truncation for model requests."""

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.model.tasks import TokenUsage


def _check_maximum(maximum: int) -> None:
    if type(maximum) is not int or maximum < 0:
        raise InvalidValue("A token budget must be a nonnegative integer.")


def _utf8(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        pass
    raise InvalidValue("The tokenizer requires valid Unicode text.")


class Utf8ByteBound:
    """Estimate a bound for byte-level tokenization of plain text, excluding message framing."""

    async def count(self, context: RequestContext, text: str) -> TokenUsage:
        """Return one estimated token per UTF-8 byte. Reject unpaired surrogates."""
        return TokenUsage(basis="estimated", count=len(_utf8(text)), estimator="utf8-byte-bound")

    async def truncate(self, context: RequestContext, text: str, maximum: int) -> str:
        """Keep the longest whole-character prefix within the given UTF-8 byte budget."""
        _check_maximum(maximum)
        encoded = _utf8(text)
        if len(encoded) <= maximum:
            return text
        # Only the final scalar in this prefix can be incomplete: the full input encoded strictly.
        return encoded[:maximum].decode("utf-8", errors="ignore")


class UnknownTokenizer:
    """Represent the absence of a configured local counting method."""

    async def count(self, context: RequestContext, text: str) -> TokenUsage:
        """Return an unknown count even when the input happens to be empty."""
        return TokenUsage(basis="unknown", count=None)

    async def truncate(self, context: RequestContext, text: str, maximum: int) -> str:
        """Return the empty prefix for an empty input or zero budget, or refuse an unknown bound."""
        _check_maximum(maximum)
        if not text or maximum == 0:
            return ""
        raise InvalidValue("A local tokenizer is required to bound a nonempty input.")
