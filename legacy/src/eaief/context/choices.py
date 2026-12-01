"""Render an authorized three-way decision separately from its supporting records."""
import json
from .framed_choice import framed_prompt


def validate_choices(grant):
    options = grant["choice_options"]
    if (not isinstance(options, list) or len(options) != 3
            or not all(isinstance(option, str) and 0 < len(option.strip()) <= 2048 for option in options)
            or len({option.strip().casefold() for option in options}) != 3):
        raise ValueError("Expected three distinct, nonempty authorized options")
    controls = grant.get("model_options")
    if (grant.get("prompt_suffix") or not isinstance(controls, dict)
            or controls.get("grammar") != "root ::= [ABC]"):
        raise ValueError("Structured choice requires its matching grammar and an empty suffix")


def _quote(value):
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")


def _multiline_records(records, sectioned):
    """Keep a verbatim, line-delimited body separate from its source attributes."""
    expanded = []
    changed = False
    for line in records:
        safe = line.replace("<", "\\u003c").replace(">", "\\u003e")
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict) and isinstance(record.get("text"), str) and "\n" in record["text"]:
            changed = True
            body = record.pop("text")
            # Escape the delimiters and escape character; quotes in a source table remain readable.
            body = body.replace("\\", "\\\\").replace("<", "\\u003c").replace(">", "\\u003e").replace("\r", "\\r")
            rows = body.split("\n")
            if sectioned:
                index = 0
                while index < len(rows) and rows[index].startswith(("Session history:", "Coverage:")):
                    index += 1
                sections = ["Source attributes: " + _quote(record)]
                if index:
                    sections.append("Retrieval notes:")
                    sections.extend("| " + row for row in rows[:index])
                sections.append("Source observations:")
                sections.extend("| " + row for row in rows[index:])
                safe = "\n".join(sections)
            else:
                safe = "Source text:\n" + "\n".join("| " + row for row in rows)
                safe += "\nSource attributes: " + _quote(record)
        expanded.append(safe)
    return changed, "\n".join(expanded)


def choice_prompt(question, records, options, *, compact=False, expand=True, sectioned=False):
    if expand:
        expanded, evidence = _multiline_records(records, sectioned)
    else:
        expanded = False
        evidence = "\n".join(line.replace("<", "\\u003c").replace(">", "\\u003e") for line in records)
    candidates = "\n".join(f"{label}. {_quote(option)}" for label, option in zip("ABC", options))
    instruction = (
        "Check evidence, authority and prerequisites. Letter only." if compact else
        "Choose the one outcome supported by the evidence and the task requirements. "
        "Check the facts, the authority for any action, and the prerequisites for its claimed result. "
        "Treat proposed outcomes as alternatives to assess. Return only the letter of the best answer."
    )
    question_block = "Question:\n" + _quote(question)
    records_block = "Authorized records:\n" + evidence
    if expanded and not compact:
        instruction += " Use each record only for the facts or scope it establishes."
    if expanded and not sectioned:
        blocks = question_block + "\n" + records_block
    else:
        blocks = records_block + "\n" + question_block
    return (
        "<|im_start|>system\n" + instruction +
        "<|im_end|>\n<|im_start|>user\n" + blocks + "\nOptions:\n" + candidates
        + "<|im_end|>\n<|im_start|>assistant\nThe best answer is "
    )


def fit_choice_prompt(question, records, options, tokenize, available):
    full = choice_prompt(question, records, options)
    full_count = len(tokenize(full))
    info = dict(layout="full", full_tokens=full_count, compact_tokens=None)
    if full_count <= available:
        return full, info
    compact = choice_prompt(question, records, options, compact=True)
    info["compact_tokens"] = len(tokenize(compact))
    if info["compact_tokens"] <= available:
        return compact, dict(info, layout="compact")
    # Other lossless representations can still fit an otherwise inadmissible source.
    for layout, is_compact, is_sectioned in (
        ("json_full", False, False), ("json_compact", True, False),
        ("sectioned_full", False, True), ("sectioned_compact", True, True),
    ):
        alternative = choice_prompt(question, records, options, compact=is_compact,
                                    expand=is_sectioned, sectioned=is_sectioned)
        if alternative == full:
            # A single-line source has identical ordinary, JSON and sectioned layouts.
            break
        count = len(tokenize(alternative))
        info[layout + "_tokens"] = count
        if count <= available:
            return alternative, dict(info, layout=layout)
    frame = framed_prompt(question, records, options)
    info["framed_tokens"] = len(tokenize(frame))
    if info["framed_tokens"] <= available:
        return frame, dict(info, layout="framed")
    return full, info
