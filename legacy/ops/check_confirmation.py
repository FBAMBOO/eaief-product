"""Check an offline EAIEF response against the local packet. No ledger or approval writes."""
import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re
import sys


OPS = Path(__file__).resolve().parent
ROOT = OPS.parent
MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 20_000
MODEL_KEYS = {"schema", "packet_sha256", "dag_sha256", "exported_at", "timezone", "answers"}
ANSWER_KEYS = {"item_id", "subject_sha256", "decision", "fields", "completion"}
DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
MINUTE = DAY + "T" + CLOCK
STAMP = MINUTE + r":[0-5][0-9](?:\.[0-9]{1,6})?(?:Z|[+-]" + CLOCK + ")"
TRIM = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
DEFERRED = {"pending arrangement", "not adopt temporarily", "postpone registration", "temporary absence of business samples", "lacking actual values", "Currently unavailable", "window pending"}


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON contains repeat keys")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("JSON contains non-standard values")


def decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_duplicates, parse_constant=reject_constant)


def check_shape(value, expected, where):
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"{where} Fields do not match export format")


def check_string(value, where):
    if not isinstance(value, str):
        raise ValueError(f"{where} _Other Organiser")
    try:
        units = len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        raise ValueError(f"{where} Organisation Unicode Character") from None
    if units > MAX_TEXT:
        raise ValueError(f"{where} More than {MAX_TEXT} items UTF-16 Units")
    return value.strip(TRIM)


def check_calendar(value, pattern, where):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"{where} Date time format does not match")
    try:
        if pattern == DAY:
            return date.fromisoformat(value)
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{where} Date time invalid") from None


def check_entry(answer, item):
    node = item["id"]
    if answer["subject_sha256"] != item.get("subjectSha256"):
        raise ValueError(f"{node} Not in line with current artifact condition")
    decision = check_string(answer["decision"], node + ".decision")
    if decision and answer["decision"] not in item["decisions"]:
        raise ValueError(f"{node} Decides not to include the matter in the option")
    specs = {field["key"]: field for field in item["fields"]}
    incoming = answer["fields"]
    if not isinstance(incoming, dict) or set(incoming) - specs.keys():
        raise ValueError(f"{node}.fields To be completed by field of the matter")
    values = {}
    times = {}
    for key, value in incoming.items():
        where = f"{node}.{key}"
        field = specs[key]
        trimmed = check_string(value, where)
        if not trimmed:
            continue
        values[key] = trimmed
        if "options" in field and value not in field["options"]:
            raise ValueError(f"{where} Not in list of options")
        if field.get("format") == "sha256" and not re.fullmatch("[a-fA-F0-9]{64}", trimmed):
            raise ValueError(f"{where} Yes 64 Hexadecimal SHA-256")
        if field["type"] in {"date", "datetime-local"}:
            times[key] = check_calendar(trimmed, DAY if field["type"] == "date" else MINUTE, where)
    if item.get("subjectSha256") and "subject_sha256" in values:
        if values["subject_sha256"].lower() != item["subjectSha256"].lower():
            raise ValueError(f"{node}.subject_sha256 Different from the digest of the objects recorded for implementation")
    if "producer_id" in values and values["producer_id"] == values.get("reviewer_id"):
        raise ValueError(f"{node} There must be a difference between the enforcer and the independent assessor")
    for start, end in (("window_start", "window_end"), ("valid_from", "expires_at"), ("exported_at", "valid_until")):
        if start in times and end in times and times[start] >= times[end]:
            raise ValueError(f"{node}.{end} must be later than {start}")
    if "window_end" in times and "expires_at" in times and times["window_end"] > times["expires_at"]:
        raise ValueError(f"{node}.window_end Over the expiry date for approval")
    if "window_start" in times and "valid_from" in times and times["window_start"] < times["valid_from"]:
        raise ValueError(f"{node}.window_start Earlier than the time of entry into force of ratification")
    if not decision and not values:
        raise ValueError(f"{node} It’s a blank line answers Ignore")
    missing = [k for k, field in specs.items() if decision and k not in values and
               (field.get("required") or decision in field.get("requiredFor", []))]
    completion = "complete" if decision and not missing else "draft"
    if answer["completion"] != completion:
        raise ValueError(f"{node}.completion The paragraph should read {completion}")
    if not decision:
        kind = "notes_only"
    elif decision in item["positive"]:
        kind = "reported_positive"
    elif decision in DEFERRED:
        kind = "explicit_deferral"
    elif decision == "Decline adoption":
        kind = "reported_rejection"
    else:
        kind = "other_nonpositive"
    return dict(item_id=node, kind=kind, decision=decision, completion=completion, missing_fields=missing)


def validate(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("response document exceeds 8 MiB")
    doc = decode(raw)
    check_shape(doc, MODEL_KEYS, "Document of reply")
    if doc["schema"] != "eaief-human-responses-v1" or doc["timezone"] != "Asia/Shanghai":
        raise ValueError("Reply Schema or Time Zone does not match this table")
    check_calendar(doc["exported_at"], STAMP, "exported_at")
    # Make local imports work under -I and keep even plain python invocations read-only.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(OPS))
    from build_confirmation_data import build_data

    packet = (ROOT / "evidence/admission/requests.json").read_bytes()
    current_sha = hashlib.sha256(packet).hexdigest()
    dag_sha = decode(packet)["dag_sha256"]
    catalog = build_data(ROOT)
    if not (doc["packet_sha256"] == current_sha == catalog["packetSha256"] and
            doc["dag_sha256"] == dag_sha == catalog["dagSha256"]):
        raise ValueError("Response does not match current confirmation package or task DAG data")
    items = {item["id"]: item for group in catalog["groups"] for item in group["items"]}
    answers = doc["answers"]
    if not isinstance(answers, list) or not 1 <= len(answers) <= len(items):
        raise ValueError("Iswers must contain an array of one or more filled items")
    seen = set()
    rows = []
    for index, answer in enumerate(answers):
        where = f"answers[{index}]"
        check_shape(answer, ANSWER_KEYS, where)
        node = answer["item_id"]
        if not isinstance(node, str) or node not in items:
            raise ValueError(f"{where}.item_id Not in line with current confirmation package")
        if node in seen:
            raise ValueError(f"{node} Repeat")
        seen.add(node)
        rows.append(check_entry(answer, items[node]))
    return dict(valid=True, response_sha256=hashlib.sha256(raw).hexdigest(), packet_sha256=current_sha,
                dag_sha256=dag_sha, exported_at=doc["exported_at"], timezone=doc["timezone"],
                unanswered=len(items) - len(rows), completion_counts=dict(Counter(r["completion"] for r in rows)),
                response_counts=dict(Counter(r["kind"] for r in rows)), answers=rows,
                authority_verified=False, ledger_updates=0)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Read-only, verify the response documents for this off-line confirmation form.")
    parser.add_argument("response", type=Path, help="JSON path exported from the offline confirmation list")
    args = parser.parse_args()
    try:
        result = validate(args.response)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"valid": False, "error": str(error), "ledger_updates": 0}, ensure_ascii=False))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
