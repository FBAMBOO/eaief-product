"""Versioned deterministic input framing. All variable text is carried inside a typed field."""

import base64

from eaief.kernel.canonical import canonical_json
from eaief.model import ContextItem
from eaief.model.context import StrategyVersion

from .selection import Selection

FORMAT = StrategyVersion(name="eaief-context", version="1")
ORDER = StrategyVersion(name="pins-first", version="1")
COMPRESSION = StrategyVersion(name="whole-segments", version="1")


def encoded(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def render(selection: Selection, items: tuple[ContextItem, ...]) -> str:
    """Encode exact text and provenance separately from the fixed framework boundary."""
    spec = selection.gate.specification
    header = canonical_json(
        {
            "format": FORMAT.model_dump(mode="json"),
            "specification": encoded(canonical_json(spec.model_dump(mode="json")).decode()),
            "specification_origin": selection.gate.origin,
            "conditions": [
                c.model_dump(mode="json") for c in selection.gate.publication.condition_details
            ],
            "gaps": [g.model_dump(mode="json") for g in selection.gaps],
            "conflicts": [c.model_dump(mode="json") for c in selection.conflicts],
        }
    )
    frames = [f"<context>{encoded(header.decode())}</context>"]
    for item in items:
        metadata = item.model_dump(mode="json", exclude={"text", "tokens"})
        frames.append(
            f'<item meta="{encoded(canonical_json(metadata).decode())}">{encoded(item.text)}</item>'
        )
    return "\n".join(frames)
