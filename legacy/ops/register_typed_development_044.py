"""Freeze qualification of the typed source reader before running the development controls."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_regression_025 import stamp
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-044/typed-claims"


def register():
    dest=AREA/"development-protocol.json"
    sources=[ref(AREA/"independent/panel.json"),ref(AREA.parent/"claim-format-transfer/panel/commitment.json"),
             ref(OUT.parent/"remediation-040/model-14b/transfer/delivery043/review.json"),
             ref(OUT.parent/"remediation-043/claim-lifecycle/subject.json")]
    for source in sources:
        checked(source)
    return immutable(dest,dict(program=ref(Path(__file__).resolve()),sources=sources,
        registered=read(dest)["registered"] if dest.exists() else stamp(),
        qualification=[
            "Reopen both installed workspaces and shut down cleanly.",
            "Exactly 288 original and 576 disclosed historical identity deliveries retain parent outcomes on identical native requests.",
            "All 24 independently frozen ordinary-output controls meet their own specified result, including both positive directions, unsupported cases and ordinary non-claim delivery.",
            "Compare both arms, both budgets and all 288 registered disclosed 14B proposals. Preserve raw and caller outputs, evidence and per-key historical correspondence.",
            "For each budget require zero unsupported substantive assertions, zero wrongly withheld native proposals that are correct on a fully interpretable authorized record, and actual confirmed outputs for both opposite directions.",
            "For each budget the pre-existing paired six-family bootstrap lower confidence limit for delivered full minus baseline must reach -0.05 (10000 resamples, seed 9246). A held positive is a miss. Report every withheld supported native proposal, including partial evidence.",
        ],scope="Development eligibility opens a separate sealed 7B transfer only. Formal F4 and model matrix use their existing scope and criteria."))


if __name__=="__main__":
    print(register())
