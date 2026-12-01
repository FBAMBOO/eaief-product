"""Bind the original quality gate, fresh blind and engineering evidence to the same installed build."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-034"


def verify():
    inputs = {k: ref(AREA / "review" / name) for k, name in (
        ("original", "overall-gate.json"), ("blind", "blind-fresh.json"), ("installation", "installation.json"))}
    inputs["diagnosis_030"] = ref(OUT.parent / "remediation-031/diagnosis/independent.json")
    inputs["historical_admission"] = ref(AREA / "review/historical-admission.json")
    original, blind, install, diagnosis, historical = (read(checked(link)) for link in inputs.values())
    candidate = ref(OUT.parent / "release-034/candidate/EAIEF-REF.zip")
    assert original["candidate"] == install["candidate"] == blind["candidates"]["034"] == candidate
    assert historical["formal_candidate"] == candidate
    assert original["model_sha256"] == blind["model_sha256"] and original["margin"] == -.05
    summary = {}
    for mode in ("fixed", "free"):
        panel = original["regimes"][mode]
        assert panel["per_arm"] == 72 and len(panel["keys"]) == 144
        by_key = {(r["task"], r["seed"]): r for r in panel["keys"] if r["arm"] == "D_full"}
        repaired = []
        for r in diagnosis["discordant"]:
            if r["mode"] == mode and r["result"] == "harm":
                updated = by_key[r["task"], r["seed"]]
                assert updated["expected"] == r["gold"]
                if updated["correct"]:
                    repaired.append([r["task"], r["seed"]])
        assert panel["noninferior"] == (panel["paired_ci95"][0] >= original["margin"])
        contrast = blind["comparisons"][mode]["contrasts"]["034_retrieval"]
        assert contrast["noninferior"] == (contrast["ci95"][0] >= original["margin"])
        summary[mode] = dict(original_scores=panel["arm_scores"], paired=panel["paired"], original_ci95=panel["paired_ci95"],
            original_pass=panel["noninferior"], repaired_030_harms=repaired, blind_contrast=contrast,
            blind_scores={a: blind["results"][mode]["034/"+a] for a in ("D_full", "baseline")})
    primary = all(r["original_pass"] for r in summary.values())
    assert primary == original["all_noninferior"]
    return immutable(AREA / "review/outcome.json", dict(program=ref(Path(__file__).resolve()), candidate=candidate,
        inputs=inputs, original_pass=primary, installation_disposition=install["disposition"],
        engineering_blind_pass=blind["engineering_pass"], regimes=summary,
        disposition="ORIGINAL_CRITERION_MET" if primary else "HOLD_NONINFERIORITY",
        scope="Original paired efficacy, new blind and installation keep their own criteria. No formal gate or reference change is inferred here."))


if __name__ == "__main__":
    print(verify())
