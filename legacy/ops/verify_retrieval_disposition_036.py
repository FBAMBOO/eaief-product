"""Join the original lost keys, prospective blind and cold installation without mixing populations."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, read, checked, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-036"


def verify():
    links = {name: ref(AREA / "review" / filename) for name, filename in (
        ("original", "overall-gate.json"), ("blind", "blind-fresh.json"), ("installation", "installation.json"))}
    links["basis_030"] = ref(OUT.parent / "remediation-031/diagnosis/independent.json")
    links["prior_035"] = ref(OUT.parent / "remediation-035/review/overall-gate.json")
    links["development"] = ref(OUT.parent / "remediation-034/block-order-development/review.json")
    grade, holdout, installed = (read(checked(links[k])) for k in ("original", "blind", "installation"))
    basis = read(checked(links["basis_030"]))
    parent = read(checked(links["prior_035"]))
    candidate = ref(OUT.parent / "release-036/candidate/EAIEF-REF.zip")
    assert grade["candidate"] == holdout["candidates"]["036"] == installed["candidate"] == candidate
    assert holdout["candidates"]["035"] == parent["candidate"] and grade["model_sha256"] == holdout["model_sha256"]
    assert grade["margin"] == parent["margin"] == -.05
    regimes = {}
    for mode in ("fixed","free"):
        group = grade["regimes"][mode]
        before = {(r["task"], r["arm"], r["seed"]):r for r in parent["regimes"][mode]["keys"]}
        after = {(r["task"], r["arm"], r["seed"]):r for r in group["keys"]}
        assert set(before) == set(after) and len(after) == 144
        improved, regressed, harm = [], [], []
        for key, row in after.items():
            other = before[key]
            assert row["expected"] == other["expected"]
            if row["arm"] == "baseline":
                assert row["actual"] == other["actual"]
                continue
            entry = dict(task=row["task"],seed=row["seed"],expected=row["expected"],prior=other["actual"],actual=row["actual"],raw=row["raw"])
            if row["correct"] != other["correct"]:
                (improved if row["correct"] else regressed).append(entry)
            if not row["correct"] and after[row["task"],"baseline",row["seed"]]["correct"]:
                harm.append(entry)
        starting = [r for r in basis["discordant"] if r["mode"] == mode and r["result"] == "harm"]
        repaired = [[r["task"],r["seed"]] for r in starting if after[r["task"],"D_full",r["seed"]]["correct"]]
        blind = holdout["comparisons"][mode]["contrasts"]["036_retrieval"]
        assert group["noninferior"] == (group["paired_ci95"][0]>=grade["margin"])
        assert blind["noninferior"] == (blind["ci95"][0]>=grade["margin"]) and len(starting)==3
        regimes[mode] = dict(scores=group["arm_scores"],paired=group["paired"],ci95=group["paired_ci95"],
            original_met=group["noninferior"],original_030_harms_repaired=repaired,harmed_vs_baseline=harm,
            improved_vs_035=improved,regressed_vs_035=regressed,blind=blind,
            blind_scores={a:holdout["results"][mode]["036/"+a] for a in ("D_full","baseline")})
    original_met = all(r["original_met"] for r in regimes.values())
    blind_met = all(r["blind"]["noninferior"] for r in regimes.values())
    assert original_met==grade["all_noninferior"] and blind_met==holdout["blind_noninferior_in_both"]
    return immutable(AREA / "review/outcome.json", dict(program=ref(Path(__file__).resolve()),candidate=candidate,links=links,
        regimes=regimes,original_met=original_met,blind_met=blind_met,model_gate_disposition=(
            "HOLD_ORIGINAL_NONINFERIORITY" if not original_met else "HOLD_BLIND_TRANSFER" if not blind_met else "ELIGIBLE_FOR_FURTHER_QUALIFICATION"),
        scope="Native retrieval efficacy and transfer for this package. F2–F5 have independent dependencies."))


if __name__ == "__main__":
    print(verify())
