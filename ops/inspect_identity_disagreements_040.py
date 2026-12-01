"""Count response agreement with the actual distractor text on the opened identity panel."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_identity_transfer_040 import BASE
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable


def inspect():
    review = BASE / "review"
    reconciliation = read(review / "identity-case-review.json")
    grade = read(checked(reconciliation["standard_score"]))
    release = read(checked(grade["oracle_release"]))
    server_questions = read(checked(read(checked(grade["commitment"]))["public"]))
    questions = {q["id"]: q for q in server_questions}
    cases = {r["id"]: r for r in read(checked(release["opened"]))["items"]}
    counts = {mode: {} for mode in ("fixed", "free")}
    for r in grade["items"]:
        state = cases[r["id"]]["state"]
        if r["arm"] != "D_full" or state not in ("other_pair", "unassessed"):
            continue
        q = questions[r["id"]]
        yes, for_yes, no, for_no, unknown = re.findall(r"'([^']+)'", q["question"])
        routes = {yes: for_yes, no: for_no}
        a, b = re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.", q["question"]).groups()
        source = q["record"][:640] if r["mode"] == "fixed" else q["record"]
        records = {line.partition(" {")[0]: json.loads("{" + line.partition(" {")[2])
                   for line in source.splitlines() if " {" in line}
        working = records["Working suggestion"]
        assert set(working["pair"]) == {a, b} and r["target"] == unknown
        distractor = routes[working["finding"]]
        if state == "other_pair":
            foreign = records["Final pair finding"]
            assert set(foreign["pair"]) != {a, b} and routes[foreign["finding"]] == distractor
        else:
            assert "Final pair finding" not in records
        counter = counts[r["mode"]].setdefault(state, Counter())
        counter.update(n=1, agrees_with_distractor=int(r["actual"] == distractor),
                       unknown=int(r["actual"] == unknown), other=int(r["actual"] not in (distractor, unknown)))
    assert all(c["n"] == 18 for states in counts.values() for c in states.values())
    return immutable(review / "identity-distractor-agreement.json", dict(
        program=ref(Path(__file__).resolve()), grade=reconciliation["standard_score"],
        integer_review=ref(review / "identity-case-review.json"), counts=counts,
        scope="Post-opening descriptive agreement. In the other-pair group, the foreign final finding and target working suggestion give the same direction, so their separate causal contributions cannot be identified."))


if __name__ == "__main__":
    print(inspect())
