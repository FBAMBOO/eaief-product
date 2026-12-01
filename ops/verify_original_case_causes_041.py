"""Join source-identity interventions to the complete subsequent original 036/7B paired gate."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    area = OUT.parent / "remediation-040"
    locator = ref(area / "serialized-source/empty-locator-pairs.json")
    matched = read(checked(locator))
    old = read(checked(matched["original"]))
    intervention = read(checked(read(checked(matched["review"]))["sealed"]))
    gate = ref(area / "order-capability/review/overall-gate.json")
    formal = read(checked(gate))
    current = read(checked(formal["sealed"]))
    subject = read(checked(formal["descriptor"]))
    assert subject["previous_descriptor"] == matched["model"] and subject["candidate"] == current["candidate"]
    subjects = [read(checked(matched["model"])), subject]
    assert all(x["assets"]["weights"] == formal["model_sha256"] for x in subjects)
    plan = read(checked(current["registration"]))
    panels = {}
    with closing(sqlite3.connect(checked(intervention["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        for mode in ("fixed", "free"):
            a = load(old["regimes"][mode]["rows"])
            b = load(current["regimes"][mode]["rows"])
            oracle = read(checked(plan["sources"][mode]["frozen_fields"]["preexisting_key"]))
            harms = {(task, seed) for (task, arm, seed), (_, row, _, _) in b.items() if arm == "baseline"
                     and row["delivery"]["response"]["content"].strip() == oracle[task][str(seed)]
                     and b[task, "D_full", seed][1]["delivery"]["response"]["content"].strip() != oracle[task][str(seed)]}
            assert harms == set(map(tuple, formal["regimes"][mode]["harms"]))
            results = []
            for item in matched["pairs"]:
                if (item["mode"], item["condition"]) != (mode, "empty_original_json"):
                    continue
                task, seed = item["task"], item["seed"]
                base, whole = (b[task, arm, seed] for arm in ("baseline", "D_full"))
                earlier = a[task, "baseline", seed]
                assert earlier[0] == item["baseline_raw"] and earlier[1]["receipt"]["body"] == base[1]["receipt"]["body"]
                assert earlier[1]["prompt"] == base[1]["prompt"] and earlier[1]["options"] == base[1]["options"] == whole[1]["options"]
                raw, digest = db.execute("SELECT raw,sha256 FROM cells WHERE mode=? AND task=? AND seed=? AND condition=?",
                                         (mode, task, seed, item["condition"])).fetchone()
                assert sha256(raw).hexdigest() == digest == item["matched_raw"]
                mid = json.loads(raw)
                bodies = [r[1]["receipt"]["body"] for r in (base, whole)] + [mid["body"]]
                assert all({k:v for k,v in body.items() if k != "prompt"} ==
                           {k:v for k,v in bodies[0].items() if k != "prompt"} for body in bodies)
                responses = [base[1]["delivery"]["response"], mid["response"], whole[1]["delivery"]["response"]]
                assert all(r["model"] == responses[0]["model"] and not r["truncated"] for r in responses)
                assert [r["prompt"] for r in responses] == [base[1]["prompt"], mid["prompt"], whole[1]["prompt"]]
                assert item["after"] == {k:whole[1]["evidence"][0][k] for k in ("scope","root")}
                values = [r["content"].strip() for r in responses]
                assert values[:2] == [item["baseline"], item["observed"]] and item["gold"] == oracle[task][str(seed)]
                results.append(dict(task=task, seed=seed, gold=item["gold"], decisions=values,
                                    baseline_raw=base[0], empty_matched_locator_raw=digest, full_raw=whole[0]))
            assert len(results) == 4 and harms <= {(v["task"], v["seed"]) for v in results}
            panels[mode] = dict(all_harms=sorted(harms), matched_rows=results)
    return immutable(OUT.parent / "remediation-041/row-index/original-causes.json", dict(
        program=ref(Path(__file__).resolve()), locator_study=locator, formal_gate=gate, intermediate_run=ref(checked(intervention["raw"])),
        columns=["ordinary 036 no retrieval", "same empty text with full-arm locators", "ordinary 036 retrieved source"],
        regimes=panels, scope="The historical intermediate is a diagnostic 7B receiver call. Input control equality binds it to the 036 original baseline. The last transition includes source text and the normal multiline layout; it does not isolate either separately."))


if __name__ == "__main__":
    print(verify())
