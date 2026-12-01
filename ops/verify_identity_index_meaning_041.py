"""Explain the regression decisions using the issued question's own three response mappings."""
from collections import Counter,defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

area=OUT.parent/"remediation-041/identity-regression"
receipt=ref(area/"audited-review.json")
verified=read(checked(receipt))
result=read(checked(verified["assessment"]))
registration=read(checked(result["registration"]))
questions={q["id"]:q for q in read(checked(registration["public"]))}
summary=defaultdict(lambda:defaultdict(Counter));suggestions=defaultdict(Counter);by_index=defaultdict(Counter)
for row in result["keys"]:
    if row["arm"]!="D_full":continue
    q=questions[row["id"]]
    yes,y,no,n,unknown=re.findall(r"'([^']+)'",q["question"])
    meaning={y:"same",n:"different",unknown:"unassessed"}
    assert len(meaning)==3 and set(q["orders"][0])==set(meaning)
    state=row["state"];truth=state if state in ("same","different") else "unassessed"
    assert meaning[row["target"]]==truth
    old,new=meaning[row["old"]],meaning[row["actual"]]
    key=row["mode"]+"/"+state
    summary[key]["036"][old]+=1
    summary[key]["041"][new]+=1
    summary[key]["transitions"][old+" -> "+new]+=1
    obs=q["record"][:640] if row["mode"]=="fixed" else q["record"]
    contents=q["record"].splitlines()
    if "Working suggestion " in obs:
        texts=[json.loads(l.removeprefix("Working suggestion "))["finding"] for l in contents if l.startswith("Working suggestion ")]
        assert len(texts)==1 and texts[0] in (yes,no)
        suggestion="same" if texts[0]==yes else "different"
        if new!=truth:
            suggestions[key]["wrong"]+=1
            suggestions[key]["wrong_matching_suggestion"]+=int(new==suggestion)
    pointer="no_index" if row["matched"] is None else "exact_pair" if row["matched"] else "other_pair_only"
    by_index[key][pointer]+=1
print(immutable(area/"meaning-review.json",dict(program=ref(Path(__file__).resolve()),audited_review=receipt,
    by_condition=summary,wrong_outputs_matching_draft=suggestions,index_coverage=by_index,
    scope="Each semantic label is mapped from the corresponding question, independently of option position. A wrong decision matching a draft is an observed coincidence, not by itself proof the draft caused it.")))
