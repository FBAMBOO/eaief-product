"""Build literal row references from the question and the already reopened source text."""
import json
import re


TOKEN = re.compile(r"[\w]+(?:[-./#][\w]+)*")
ROW = re.compile(r"^\s*([^{}\[\]\t|:]{2,80}?)(?:\s*:\s*|\s+)([\[{].*)$")


def _identifiers(question):
    return {token for token in TOKEN.findall(question)
            if any(c.isdigit() for c in token) and any(c.isalpha() for c in token)}


def _together(value, identifiers):
    pending = [value]
    while pending:
        container = pending.pop()
        values = container.values() if isinstance(container, dict) else container
        if identifiers <= {item for item in values if isinstance(item, str)}:
            return True
        pending.extend(item for item in values if isinstance(item, (dict, list)))
    return False


def index_records(question, records):
    identifiers = _identifiers(question)
    if len(identifiers) < 2:
        return ""
    folded = " ".join(question.casefold().split())
    result = []
    for number, record in enumerate(records, 1):
        try:
            document = json.loads(record)
        except (ValueError, RecursionError):
            continue
        if not isinstance(document, dict) or not isinstance(document.get("text"), str):
            continue
        labels = {}
        for line, raw in enumerate(document["text"].splitlines(), 1):
            match = ROW.fullmatch(raw)
            if not match:
                continue
            label = " ".join(match[1].split())
            if not re.search(r"(?<!\w)" + re.escape(label.casefold()) + r"(?!\w)", folded):
                continue
            try:
                body = json.loads(match[2])
            except (ValueError, RecursionError):
                continue
            row = labels.setdefault(label.casefold(), dict(document=number, label=label, labeled=0, matched_lines=[]))
            row["labeled"] += 1
            if _together(body, identifiers):
                row["matched_lines"].append(line)
        result.extend(labels.values())
    if not result:
        return ""
    encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    return "Source row index (literal co-occurrence only): " + encoded.replace("<", "\\u003c").replace(">", "\\u003e")
