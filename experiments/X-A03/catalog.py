"""F0 bitemporal lookup on a trusted, current, tenant-authorized source snapshot."""
import hashlib
import json


def row_digest(row):
    """Hash the complete normalized source record, including authority and lifecycle fields."""
    raw = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def resolve(rows, mappings, aliases, query, verified_rows=frozenset()):
    """The adapter supplies source-verifier digests separately from returned payloads."""
    tenant, source, item = (query[k] for k in ("tenant", "source", "id"))
    catalog = mappings.get(source)
    if not catalog:
        return {"status":"degraded", "reason":"source_not_registered"}
    segments = {}
    tombstone = 0
    withdrawn_versions = set()
    for row in rows:
        if (row.get("tenant"), row.get("source"), row.get("id")) != (tenant, source, item):
            continue
        field = row.get("field")
        explicit = catalog.get(field)
        alias = aliases.get(source, {}).get(field)
        if alias is not None and alias != explicit:
            return {"status":"conflict", "reason":"unconfirmed_alias"}
        if explicit != query["metric"]:
            continue
        known, version = row.get("known"), row.get("version")
        if type(known) is not int or type(version) is not int or version <= 0:
            return {"status":"degraded", "reason":"missing_source_watermark_or_version"}
        lo, hi = row.get("valid_from"), row.get("valid_until")
        end = row.get("known_until")
        if type(lo) is not int or type(hi) is not int or lo >= hi:
            return {"status":"degraded", "reason":"invalid_valid_time"}
        if end is not None and (type(end) is not int or known >= end):
            return {"status":"degraded", "reason":"invalid_recorded_time"}
        if type(row.get("active")) is not bool:
            return {"status":"degraded", "reason":"unknown_lifecycle"}
        if not row["active"]:
            # The synthetic adapters encode a current object tombstone as a revision.
            tombstone = max(tombstone, version)
        if row.get("current_authorized", True) is not True:
            withdrawn_versions.add(version)
        segments.setdefault((lo, hi), []).append(row)

    selected = []
    for (lo, hi), history in segments.items():
        if not lo <= query["as_of"] < hi:
            continue
        prior = [r for r in history if r["known"] <= query["known_at"]]
        if not prior:
            continue
        # Legacy adapters emit correction starts. The next start for the exact
        # same effective interval closes the preceding implicit recording period.
        last_start = max(r["known"] for r in prior)
        for row in prior:
            if "known_until" in row:
                end = row["known_until"]
                if end is not None and query["known_at"] >= end:
                    continue
            elif row["known"] != last_start:
                continue
            selected.append(row)

    if not selected:
        return {"status":"unavailable", "reason":"no_visible_interval"}
    # Compute recorded-interval closure before dropping withdrawn revisions. A
    # withdrawn correction cannot reopen an implicit predecessor's recorded span.
    permitted = [r for r in selected if r["version"] > tombstone and r["version"] not in withdrawn_versions]
    if not permitted:
        return {"status":"unavailable", "reason":"currently_withdrawn"}
    verified = {}
    for row in permitted:
        witness = row_digest(row)
        if witness in verified_rows and row.get("verified", True) is True and row.get("value") is not None:
            verified[witness] = row
    if not verified:
        return {"status":"degraded", "reason":"unverified_or_missing_value"}
    if len(verified) != 1:
        return {"status":"conflict", "reason":"overlapping_authority"}
    row = next(iter(verified.values()))
    return {"status":"fact", "tenant":tenant, "source":source, "id":item, "metric":query["metric"],
            "version":row["version"], "field":row["field"], "value":row["value"],
            "valid_from":row["valid_from"], "valid_until":row["valid_until"], "known":row["known"],
            "dependency":[tenant, source, item, row["version"], row["field"]]}
