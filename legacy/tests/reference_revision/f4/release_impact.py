"""Verify release 009's exact changes and preserve the provenance of every benchmark key."""
from gzip import compress, decompress
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops"))
from reference_dispatch import RUN, atomic, content, encoded, read, ref, require


def inventory(package):
    with ZipFile(package) as z:
        listed = json.loads(z.read("inventory.json"))
        require(set(z.namelist()) == set(listed) | {"inventory.json"}, "Unlisted package members")
        actual = {name: sha256(z.read(name)).hexdigest() for name in listed}
    require(actual == listed, "Archive members differ from inventory")
    return actual


def run():
    previous = RUN / "reference-product-008/EAIEF-REF.zip"
    product = RUN / "reference-product-009/EAIEF-REF.zip"
    manifest = product.with_name("build.json")
    before, after = inventory(previous), inventory(product)
    declared = read(ref(manifest))
    require(declared["previous"] == ref(previous)["sha256"] and
            declared["candidate_sha256"] == ref(product)["sha256"], "Wrong release pair")
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    require(changed == {x["path"] for x in declared["changed"]} == {
        "ops/deploy/manager.py", "ops/deploy/README.md",
        "integrations/20261130/context-inspector/workspace.py",
        "integrations/20261130/context-inspector/development-components.json"
    }, "Reassess benchmark call sites for different release members")

    controls = ROOT / "evidence/revised-generic/20261130/f4"
    original = ref(controls / "registered-keys.jsonl.gz")
    previous_maps = [ref(RUN / f"{folder}/registered-keys-{v}.jsonl.gz") for folder, v in
                     (("source-impact-006","006"),("knowledge-impact-007","007"),("period-impact-008","008"))]
    def keys(source):
        rows = [json.loads(line) for line in decompress(content(source)).splitlines()]
        table = {(r["task"],r["variant"],r["seed"]):r for r in rows}
        require(len(table) == len(rows) == 1008, "Incomplete source index")
        return table
    base, v6, v7, v8 = map(keys, [original, *previous_maps])
    require(base.keys() == v6.keys() == v7.keys() == v8.keys(), "Source key sets differ")
    rows = []
    for key in sorted(base):
        task, variant, seed = key
        sources = {"original": sha256(encoded(base[key])).hexdigest()}
        for version, table in (("006",v6),("007",v7),("008",v8)):
            sources[version] = sha256(encoded(table[key])).hexdigest()
        rows.append({"task":task, "variant":variant, "seed":seed, "source_row_sha256":sources,
                     "009_per_key_rerun":False, "business_gold_score":base[key]["business_gold_score"]})
    evidence = RUN / "admission/operations-managed-session-009"
    tests = [ref(evidence / f) for f in ("ordinary-regression.json","lifecycle/manifest.json",
             "recovery/checks.json","run-001/independent-measurement.json")]
    views = [ref(RUN / ("admission/local-observations/" + name + ".json")) for name in
             ("distribution-009","views-009-current","views-009-reviewed")]
    timing = read(tests[-1])
    require(timing["candidate"] == ref(product) and timing["lost_count"] == 0 and
            read(views[0])["candidate_sha256"] == ref(product)["sha256"], "Wrong tested release")
    out = RUN / "release-impact-009"
    index = out / "registered-keys-009.jsonl.gz"
    atomic(index, compress(b"".join(encoded(row).strip().replace(b"\n",b"") + b"\n" for row in rows),mtime=0))
    atomic(out/"impact.json", encoded({"previous":ref(previous), "candidate":ref(product), "build":ref(manifest),
        "changed_members":sorted(changed),"unchanged_members":len(after)-len(changed),
        "source_indexes":[original,*previous_maps],"index":ref(index),"registered_keys":len(rows),
        "new_per_key_runs":0,"formal_business_scores":sum(row["business_gold_score"] is not None for row in rows),
        "component_treatment":"The tested deployment controller and the package's two context-inspector modes have separate direct observations. The archived business and component benchmark paths invoke the query, rule, catalog, scope, knowledge, work-order and benchmark services. Prior outputs retain their original versions and limits.",
        "direct_deployment_tests":tests,"installation_and_inspector":views}))
    print(len(rows), "benchmark provenance rows verified")


if __name__ == "__main__":
    run()
