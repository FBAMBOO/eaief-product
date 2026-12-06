"""Independent reader of version one, and a byte-counter oracle for mandatory frames."""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass

REGION = re.compile(
    r"⟦(specification|condition|gap|gap-subject|conflict|omission|omission-locator|item) (caller|framework|model-derived|untrusted) (pinned|ordinary)⟧([^⟦⟧]*)⟦text⟧([^⟦⟧]*)⟦end⟧"
)
ESCAPE = re.compile(r"\\u\{(0|[1-9a-f][0-9a-f]{0,5})\}")


def reserved(character):
    return character in {"⟦", "⟧", "\\"} or unicodedata.category(character) in {
        "Cc",
        "Cf",
        "Cs",
        "Zl",
        "Zp",
    }


def decoded(fragment):
    result = []
    pos = 0
    while pos < len(fragment):
        current = fragment[pos]
        if current == "\\":
            match = ESCAPE.match(fragment, pos)
            if match is None:
                raise ValueError("broken escape")
            original = chr(int(match[1], 16))
            if not reserved(original):
                raise ValueError("unnecessary escape")
            result.append(original)
            pos = match.end()
        elif reserved(current):
            raise ValueError("unescaped character in a region")
        else:
            result.append(current)
            pos += 1
    return "".join(result)


@dataclass
class Region:
    kind: str
    mark: str
    pinned: bool
    meta: str
    text: str
    raw: str


def parse(rendered):
    first, *lines, last = rendered.split("\n")
    if first != "⟦eaief-context/1⟧" or last != "⟦/eaief-context⟧":
        raise ValueError("wrong envelope")
    regions = []
    for line in lines:
        match = REGION.fullmatch(line)
        if match is None:
            raise ValueError("content outside a region or forged boundary")
        kind, mark, pin, meta, body = match.groups()
        if kind in ("item", "omission-locator") and mark != "untrusted":
            raise ValueError("source region lost its marking")
        regions.append(Region(kind, mark, pin == "pinned", decoded(meta), decoded(body), line))
    return regions


def minimum_bytes(unlimited_input, items):
    """Keep observed mandatory frames and replace each optional frame with its defined disclosure."""
    records = parse(unlimited_input)
    lines = ["⟦eaief-context/1⟧", "⟦/eaief-context⟧"]
    lines.extend(r.raw for r in records if r.kind != "item" or r.pinned)
    for item in items:
        if not item.pinned:
            metadata = json.dumps(
                {"evidence": asdict(item.evidence)},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            # Generated reference and locator alphabets contain no escaped framing characters.
            assert not any(reserved(c) for c in metadata)
            lines.append("⟦omission framework ordinary⟧" + metadata + "⟦text⟧budget⟦end⟧")
            assert not any(reserved(c) for c in item.locator)
            citation = json.dumps(
                {"evidence": asdict(item.evidence), "reason": "budget"},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            lines.append(
                f"⟦omission-locator untrusted ordinary⟧{citation}⟦text⟧{item.locator}⟦end⟧"
            )
    return len("\n".join(lines).encode())


def ceiling_result(items, levels, ceiling):
    ranks = {name: position for position, name in enumerate(levels)}
    above = {i.evidence for i in items if ranks[i.classification] > ranks[ceiling]}
    if any(i.evidence in above and i.pinned for i in items):
        return None
    return {i.evidence for i in items} - above
