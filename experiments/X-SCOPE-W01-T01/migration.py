"""Offline M02 trial using the signed versioned payload contracts and reference resolver."""
import copy
from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    key: tuple
    before: bytes
    after: bytes


class Migration:
    def __init__(self, builtins, encode, validate_payload, resolve_ref, enumerate_refs):
        self.builtins = {(r["type_id"], r["schema_version"]): r for r in builtins}
        self.encode = encode
        self.validate_payload = validate_payload
        self.resolve_ref = resolve_ref
        self.enumerate_refs = enumerate_refs

    def preview(self, envelope, target, tenant, reader):
        if not isinstance(tenant, str) or not tenant or envelope["namespace"] != tenant:
            raise ValueError("NAMESPACE_MISMATCH")
        if (not isinstance(envelope["id"], str) or not envelope["id"]
                or type(envelope["revision"]) is not int or envelope["revision"] < 1):
            raise ValueError("INVALID_REVISION_KEY")
        kind, version = target
        definition = self.builtins.get(target)
        if definition is None or definition["taxonomy"] != envelope["taxonomy"]:
            raise ValueError("UNKNOWN_TYPE_OR_TAXONOMY")
        if envelope.get("schema_version") != "1.0":
            raise ValueError("UNSUPPORTED_SOURCE_VERSION")
        for key in ("type", "type_id"):
            if key in envelope and envelope[key] not in (kind, definition["taxonomy"]):
                raise ValueError("UNKNOWN_OR_DIFFERENT_SOURCE_TYPE")
        self.validate_payload(definition["payload_schema"], envelope["payload"])
        refs = list(self.enumerate_refs(envelope["payload"]))
        for ref in refs:
            self.resolve_ref(ref, tenant, reader)
        new = copy.deepcopy(envelope)
        new.update(type_id=kind, schema_version=version)
        key = (tenant, envelope["id"], envelope["revision"])
        return Change(key, self.encode(envelope), self.encode(new)), refs


def apply(conn, change, *, undo=False):
    """Compare-and-swap one frozen fixture revision. Retries can observe the selected result."""
    current, replacement = (change.after, change.before) if undo else (change.before, change.after)
    with conn:
        changed = conn.execute(
            "UPDATE fixture SET body=? WHERE tenant=? AND id=? AND revision=? AND body=?",
            (replacement, *change.key, current),
        ).rowcount
        if changed == 1:
            return "RESTORED" if undo else "MIGRATED"
        row = conn.execute("SELECT body FROM fixture WHERE tenant=? AND id=? AND revision=?",
                           change.key).fetchone()
        if row == (replacement,):
            return "ALREADY_APPLIED"
        raise ValueError("STALE_OR_UNKNOWN_REVISION")
