"""Run the approved 035 temporal resolver on synthetic, revision-bound relationship witnesses."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


BASE = OUT.parent / "remediation-040"
AREA = BASE / "upstream-graphiti"
TABLE = {"L": {"registered": "observation"}, "R": {"registered": "observation"}, "links": {"registered": "directed_link"}}


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def fact(source, item, value, version=1, lo=1, hi=80, known=1):
    return dict(tenant="SIM-tenant", source=source, id=item, field="registered", version=version,
                value=value, valid_from=lo, valid_until=hi, known=known, active=True)


def endpoint(row):
    return {k: row[k] for k in ("tenant", "source", "id", "version")} | {"sha256": digest(row)}


def run():
    subject = read(BASE / "serialized-source/registration.json")["candidate"]
    path = "src/eaief/catalog/_temporal.py"
    with ZipFile(checked(subject)) as bundle:
        source = bundle.read(path)
    namespace = {}
    exec(compile(source, path, "exec"), namespace)
    resolve = namespace["resolve"]
    left, right = fact("L", "gauge-17", 48), fact("R", "registry-03", 48)
    evidence = {"relation": "calibrated_against", "from": endpoint(left), "to": endpoint(right)}
    edge = fact("links", "register-18", evidence, lo=10, hi=20, known=12)
    later = dict(right, version=2, known=14)
    alternate = dict(evidence, to=endpoint(fact("R", "registry-08", 48)))
    scenarios = [
        ("explicit ordered pair", 12, 12, [left, right, edge], True),
        ("effective start included", 10, 12, [left, right, edge], True),
        ("recorded only at a later time", 12, 11, [left, right, edge], False),
        ("effective start in future", 9, 12, [left, right, edge], False),
        ("effective end excluded", 20, 25, [left, right, edge], False),
        ("equal readings without link", 12, 12, [left, right], False),
        ("other endpoint with equal reading", 12, 12, [left, right, dict(edge, value=alternate)], False),
        ("reversed directional relation", 12, 12, [left, right, dict(edge, value=dict(evidence,
              **{"from": endpoint(right), "to": endpoint(left)}))], False),
        ("documented other relation", 12, 12, [left, right, dict(edge, value=dict(evidence, relation="inspected_with"))], False),
        ("prior version while still current", 12, 13, [left, right, later, edge], True),
        ("same reading but target revision advanced", 12, 14, [left, right, later, edge], False),
        ("fresh remapping to updated target", 12, 15, [left, right, later, edge, dict(edge,
              version=2, known=15, value=dict(evidence, to=endpoint(later)))], True),
        ("conflicting overlapping link witnesses", 13, 13, [left, right, edge,
              dict(edge, version=2, valid_from=11, value=alternate)], False),
        ("withdrawn map snapshot", 12, 18, [left, right, dict(edge, active=False, version=2)], False),
    ]
    observations = []
    for label, at, known, rows, expected in scenarios:
        witnesses = {}
        outputs = {}
        for src, item, metric in [("L", left["id"], "observation"), ("R", right["id"], "observation"),
                                  ("links", edge["id"], "directed_link")]:
            query = dict(tenant="SIM-tenant", source=src, id=item, metric=metric, as_of=at, known_at=known)
            result = resolve(rows, TABLE, {}, query, frozenset(digest(r) for r in rows))
            outputs[src] = result
            if result["status"] == "fact":
                actual, = [r for r in rows if (r["source"],r["id"],r["version"]) == (src,item,result["version"])]
                witnesses[src] = endpoint(actual)
        link = outputs["links"]
        value = link.get("value")
        supported = (len(witnesses) == 3 and value == {"relation": "calibrated_against",
                     "from": witnesses["L"], "to": witnesses["R"]})
        assert (label, supported) == (label, expected)
        observations.append(dict(case=label, as_of=at, known_at=known, expected=expected, confirmed=supported,
                                 resolver=outputs, consulted=witnesses, input_sha256=digest(rows)))
    AREA.mkdir(parents=True, exist_ok=True)
    return immutable(AREA / "isolated-replay.json", dict(program=ref(Path(__file__).resolve()), candidate=subject,
        native_temporal_member=dict(path=path, sha256=sha256(source).hexdigest()), cases=observations,
        native_called="Archive catalog._temporal.resolve directly. Hashes are computed by a synthetic fixture. The final typed, oriented two-endpoint comparison is the research harness.",
        scope="Algorithm-level evidence only. This offline fixture does not exercise the live grant/registry path, a model, Graphiti, the integrated product, or an acceptance gate."))


if __name__ == "__main__":
    print(run())
