"""Reopen prior and current budget decisions, compare the complete rendered source and actual token IDs."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import tokenize
from verify_system_reuse import checked,ref,read,OUT
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
FIELDS=("kind","known","root","scope","text","unit","valid_from","valid_until")


def unpack(prompt):
    records=prompt.split("Authorized records:\n",1)[1]
    if records.startswith("Source text:\n"):
        text,tail=records[len("Source text:\n"):].split("\nSource attributes: ",1)
        assert all(line.startswith("| ") for line in text.split("\n"))
        escapes={"\\":"\\","r":"\r","u003c":"<","u003e":">"}
        text=re.sub(r"\\(\\|r|u003c|u003e)",lambda m:escapes[m[1]],"\n".join(line[2:] for line in text.split("\n")))
        record=json.loads(tail.split("\nOptions:\n")[0])
        assert "text" not in record
        return dict(record,text=text)
    return json.loads(records.split("\nQuestion:\n")[0])


def verify(version="031"):
    folder=BASE/f"remediation-{version}/budget"
    complete=ref(folder/"end.json")
    end=read(checked(complete))
    plan=read(checked(end["registration"]))
    assert plan["archives"][version]==ref(BASE/f"release-{version}/candidate/EAIEF-REF.zip")
    assert plan["registered_at"]<=end["started"]<=end["finished"]
    prior=BASE/"remediation-029"
    counts,details={},[]
    for row_pin in end["raw"]:
        path=checked(row_pin);r=read(path)
        if "id" in r:
            family="published_boundary"
            original=prior/"review/near-limit-native/raw"/path.name.replace(version+"-","029-",1)
            before=read(original)
            assert r["source"]==before["source"] and r["documents"]==before["documents"] and r["grant"]==before["grant"]
            old,new=(bool(x["initial"].get("receipt")) for x in (before,r))
            denied=r["withdrawn"]
            assert not denied["model"] and not denied["receiver"] and denied["error_type"]=="PermissionError"
            recipient=r["initial"]["receiver"]
            assert len(recipient)==int(new)
            refusal=r["initial"].get("error")
        else:
            family="ordinary" if r["variant"]=="D_full" else "long_original" if r["budget"]==1024 else "small_budget"
            original=prior/"original/029"/path.name
            before=read(original)
            assert r["options"]==before["options"] and r["documents"]==before["documents"] and r["grant"]==before["grant"]
            old,new=bool(before["sends"]),bool(r["sends"])
            assert r["withdrawal"]==dict(refused=True,sends=0)
            recipient=[r["receipt"]] if r["receipt"] else []
            refusal=r["error"]
        [source]=r["documents"]
        assert unpack(r["prompt"])=={key:source[key] for key in FIELDS}
        assert before["prompt"].split("\nOptions:\n")[-1]==r["prompt"].split("\nOptions:\n")[-1]
        tokens=tokenize(r["prompt"]);limit=r["grant"]["token_budget"]-r["grant"]["output_cap"]
        assert new==(len(tokens)<=limit)
        if new:
            assert len(recipient)==1 and recipient[0]["body"]["prompt"]==tokens
        else:
            assert refusal=="Context exceeds the authorized token budget" and not recipient
        stats=counts.setdefault(family,Counter())
        stats.update(keys=1,previous_sent=int(old),sent=int(new),lost=int(old and not new),gained=int(new and not old))
        details.append(dict(raw=row_pin,previous=ref(original),group=family,old_sent=old,new_sent=new,
                            tokens=len(tokens),available=limit))
    assert len(details)==21 and len(counts)==4
    return immutable(folder/"review.json",dict(recalculator=ref(Path(__file__).resolve()),candidate=plan["archives"][version],
        execution=complete,registration=end["registration"],groups=counts,rows=details,
        prior_admissions_preserved=not any(v["lost"] for v in counts.values())))


if __name__=="__main__":
    print(verify(*sys.argv[1:]))
