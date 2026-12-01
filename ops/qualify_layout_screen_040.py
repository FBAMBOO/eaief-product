"""Predeclare a repair-selection rule for reversible one-factor format changes on the 7B object."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/layout"
CHANGES=("data_rows_first_extended","data_question_first_plain")


def register():
    path=AREA/"development-selection-registration.json"
    if path.exists():
        assert read(path)["program"]==ref(Path(__file__).resolve());return ref(path)
    assert not (AREA/"end.json").exists() and not (AREA/"review.json").exists()
    return immutable(path,dict(registered_at=now(),program=ref(Path(__file__).resolve()),study=ref(AREA/"registration.json"),
        alternatives=CHANGES,rule="Only advance a one-factor rendering with strictly fewer harmed anchors and all old gains preserved in each budget. Prefer existing package 036 for the order-only change if tied. Selected discordances can support only a fresh independent development screen; original and held-out qualification remain mandatory."))


def verify():
    plan=read(checked(register()))
    study=ref(AREA/"review.json");result=read(checked(study))
    assert result["registration"]==plan["study"] and plan["registered_at"]<read(checked(result["sealed"]))["finished"]
    candidates={}
    for change in CHANGES:
        regimes={}
        for mode in ("fixed","free"):
            rows=[r for r in result["cases"] if r["mode"]==mode]
            gains=[r for r in rows if r["effect"]=="gain"];harms=[r for r in rows if r["effect"]=="harm"]
            assert len(harms)==len(gains)==2
            kept=sum(r["letters"][change]==r["gold"] for r in gains)
            repaired=sum(r["letters"][change]==r["gold"] for r in harms)
            regimes[mode]=dict(retained_gains=kept,repaired_harms=repaired,eligible_for_development=kept==len(gains) and repaired>0)
        candidates[change]=regimes
    selected=next((c for c in CHANGES if all(m["eligible_for_development"] for m in candidates[c].values())),None)
    return immutable(AREA/"development-selection.json",dict(program=ref(Path(__file__).resolve()),registration=ref(AREA/"development-selection-registration.json"),
        study=study,regimes=candidates,selected=selected,scope="Discovery in eight selected harms or gains only; no model or F4 qualification."))


if __name__=="__main__":print(register() if sys.argv[1:]==["register"] else verify())
