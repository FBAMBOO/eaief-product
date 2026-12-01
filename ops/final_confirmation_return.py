"""Validate an offline return of case and gate materials against the current workbench."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
from check_confirmation import MAX_BYTES, STAMP, check_calendar, check_shape, check_string, decode
from f4_materials import SECRET, bounded_read, require

SCHEMA = "eaief-final-confirmation-materials-v1"
STATUSES = {"PROVIDED", "PENDING", "DEFER", "UNAVAILABLE"}


def validate(raw, model=None):
    require(len(raw) <= MAX_BYTES, "Overwhelming submissions 8 MiB")
    data = decode(raw)
    check_shape(data, {"schema", "catalog_sha256", "exported_at", "items"}, "Response to submissions")
    require(data["schema"] == SCHEMA, "The material response format is different")
    stamp = check_calendar(data["exported_at"], STAMP, "exported_at")
    require(stamp <= datetime.now(timezone.utc), "Material response time is later than current")

    if model is None:
        from final_confirmation_data import build
        model = build(OPS.parent)
    require(data["catalog_sha256"] == model["catalog_sha256"], "Material response is different from current directory")
    allowed = {item["id"]: {field["id"] for field in item["fields"]}
               for section in ("groups", "cases", "gates") for item in model[section]}
    rows = data["items"]
    require(isinstance(rows, list) and 1 <= len(rows) <= len(allowed), "Reply to at least one current material matter")
    seen = set()
    for row in rows:
        check_shape(row, {"id", "status", "fields"}, "Material matters")
        key = row["id"]
        require(isinstance(key, str) and key in allowed and key not in seen, "Material matters are unknown or duplicated")
        seen.add(key)
        status = row["status"]
        require(isinstance(status, str) and status in STATUSES, f"{key} Material status invalid")
        fields = row["fields"]
        require(isinstance(fields, dict) and fields.keys() <= allowed[key], f"{key} The material field is unknown")
        require(status != "PROVIDED" or fields, f"{key} Specifics to be filled in when selecting the contribution")
        for field, value in fields.items():
            require(bool(check_string(value, f"{key}.{field}")), f"{key}.{field} Content is empty")
            require(not SECRET.search(value), f"{key}.{field} Please use the controlled material to quote and remove the evidence")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("response", type=Path)
    args = parser.parse_args()
    try:
        result = validate(bounded_read(args.response))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Verify Failed:{exc}\n")
    print(f"Reconciling {len(result['items'])} Responses to submissions, table of contents {result['catalog_sha256']}.")
