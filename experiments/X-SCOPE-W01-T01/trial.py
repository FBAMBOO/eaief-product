"""Exercise M02 against locked F1.1 binding, validation and reference fixtures."""
from contextlib import closing
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from migration import Migration, apply


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(frozen, out):
    lock = json.loads((ROOT / "contracts/import.json").read_bytes())
    manifest = frozen / "f1/SIGNING_MANIFEST.sha256"
    if digest(manifest) != lock["f1_subject_sha256"]:
        raise ValueError("F1.1 signing manifest mismatch")
    for line in manifest.read_text(encoding="utf8").splitlines():
        expected, path = line.split("  ", 1)
        if digest(frozen / path) != expected:
            raise ValueError(path)
    sys.path.insert(0, str(frozen / "f1/p01"))
    import rfc8785
    from records import Registry
    from server import DEFS, TYPES, Deny, checked, ref_key, walk_refs
    from test_p01 import sample

    out.mkdir(parents=True, exist_ok=False)
    records, readers = {}, {}
    authority = Registry(records, readers, {}, {}, {})
    reader = "sim:m02-reader"
    migration = Migration(TYPES.values(), rfc8785.dumps,
                          lambda pointer, body: checked(pointer.split("/")[-1], body),
                          authority.resolve, walk_refs)
    observations = []

    def check(label, actual, expected):
        observations.append(dict(case=label, expected=expected, actual=actual, passed=actual == expected))

    def rejected(label, call):
        try:
            call()
        except (Deny, ValueError):
            check(label, "rejected", "rejected")
        else:
            check(label, "accepted", "rejected")

    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE fixture(tenant TEXT,id TEXT,revision INTEGER,body BLOB,"
                   "PRIMARY KEY(tenant,id,revision))")
        for type_id, row in TYPES.items():
            schema_name = row["payload_schema"].split("/")[-1]
            body = sample(DEFS[schema_name])
            tenant = "sim"
            for ref in walk_refs(body):
                ref.update(tenant=tenant)
                key = ref_key(ref)
                records[key] = dict(tenant=tenant, id=ref["id"], revision=ref["revision"], resource_kind=ref["kind"])
                readers[key] = [reader]
            env = dict(namespace=tenant, id=type_id, revision=1, taxonomy=row["taxonomy"],
                       schema_version="1.0", payload=body)
            key = (type_id, row["schema_version"])
            stored = rfc8785.dumps(env)
            db.execute("INSERT INTO fixture VALUES (?,?,?,?)", (tenant, type_id, 1, stored))
            db.commit()
            writes = db.total_changes
            change, refs = migration.preview(env, key, tenant, reader)
            check(type_id + "/dry-run-writes", db.total_changes - writes, 0)
            check(type_id + "/canonical-roundtrip", rfc8785.dumps(json.loads(change.after)) == change.after, True)
            check(type_id + "/payload", json.loads(change.after)["payload"], body)
            check(type_id + "/affected-refs", refs, list(walk_refs(body)))
            check(type_id + "/migrate", apply(db, change), "MIGRATED")
            check(type_id + "/retry", apply(db, change), "ALREADY_APPLIED")
            check(type_id + "/undo", apply(db, change, undo=True), "RESTORED")
            check(type_id + "/restored-bytes", db.execute("SELECT body FROM fixture WHERE id=?", (type_id,)).fetchone()[0] == stored, True)
            rejected(type_id + "/unknown-type", lambda: migration.preview(env, ("unknown", "2.0"), tenant, reader))
            rejected(type_id + "/unknown-version", lambda: migration.preview(env, (type_id, "2.1"), tenant, reader))
            rejected(type_id + "/wrong-namespace", lambda: migration.preview(env, key, "other", reader))
            rejected(type_id + "/wrong-taxonomy", lambda: migration.preview(dict(env, taxonomy="T99"), key, tenant, reader))
            rejected(type_id + "/unknown-source-version", lambda: migration.preview(dict(env, schema_version="v9"), key, tenant, reader))
            for field in ("type", "type_id"):
                rejected(type_id + "/unknown-source-" + field,
                         lambda: migration.preview(dict(env, **{field: "unknown"}), key, tenant, reader))
            if refs:
                denied = copy.deepcopy(env)
                first = next(walk_refs(denied["payload"]))
                first["tenant"] = "other"
                rejected(type_id + "/cross-tenant-ref", lambda: migration.preview(denied, key, tenant, reader))
                first.update(tenant=tenant, revision=12345)
                rejected(type_id + "/missing-revision", lambda: migration.preview(denied, key, tenant, reader))
                rejected(type_id + "/ungranted-reader", lambda: migration.preview(env, key, tenant, "sim:ungranted"))
            db.execute("UPDATE fixture SET body=? WHERE id=?", (b"newer unrelated content", type_id))
            rejected(type_id + "/stale-write", lambda: apply(db, change))
        example = json.loads((frozen / "contracts/examples.v2.json").read_bytes())["InformationObject"]
        checked("InformationObject", example)
        checked("Payload_" + example["type"], example["content"])
        check("signed example canonical serialization", json.loads(rfc8785.dumps(example)), example)
    tags = sorted({r["taxonomy"] for r in TYPES.values()})
    check("legacy taxonomy coverage", tags, [f"T{i:02}" for i in range(1, 27)])
    check("versioned payload count", len(TYPES), 29)
    results = out / "observations.jsonl"
    results.write_bytes("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in observations).encode())
    report = dict(node="X-SCOPE-W01-T01", scope="F0 synthetic version and migration contract",
                  producer="Codex /root", operations=len(observations), failures=[r["case"] for r in observations if not r["passed"]],
                  sources={str(p.relative_to(ROOT)): digest(p) for p in [HERE/"migration.py", HERE/"trial.py"]},
                  signing_manifest_sha256=digest(manifest), observations_sha256=digest(results),
                  taxonomy=tags, type_ids=sorted(TYPES), external_calls=0, formal_card_accepted=False)
    (out / "manifest.json").write_bytes((json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode())
    return int(bool(report["failures"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.frozen.resolve(), args.out.resolve()))
