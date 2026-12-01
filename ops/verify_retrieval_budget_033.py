"""Verify the integrated package preserves old admissions, exact 031 inputs and all withdrawals."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_retrieval_budget_031 as first
import verify_retrieval_budget_032 as second
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=first.BASE/"remediation-033/budget"


def verify():
    final=AREA/"end.json";end=read(final);plan=read(checked(end["registration"]))
    archive=ref(first.BASE/"release-033/candidate/EAIEF-REF.zip")
    assert plan["archives"]["033"]==archive and plan["registered_at"]<=end["started"]<=end["finished"]
    prior=read(checked(ref(second.AREA/"review.json")))
    accepted_031=Counter();groups={};exact=0;rows=[]
    for pin in end["raw"]:
        item=read(checked(pin));path=checked(pin)
        previous=(second.AREA/"raw"/path.name.replace("033-","032-",1) if "id" in item else second.AREA/"032"/path.name)
        candidate=ref(previous)
        [match]=[r for r in prior["rows"] if r["raw"]==candidate]
        new=read(previous);old=read(checked(match["parent"]));ancestor=read(checked(match["previous"]))
        assert all(item["documents"]==r["documents"] and item["grant"]==r["grant"] for r in (new,old,ancestor))
        prompt=item["prompt"];original=ancestor["prompt"]
        marker="\nOptions:\n"
        assert original.rsplit(marker,1)[1]==prompt.rsplit(marker,1)[1]
        [doc]=item["documents"]
        decoder=first.unpack if "Authorized records:\nSource text:\n" in prompt else second.unpack
        assert decoder(prompt)=={k:doc[k] for k in first.FIELDS}
        if "id" in item:
            initial=item["initial"];receipts=initial["receiver"];error=initial.get("error")
            assert bool(initial["model"])==bool(receipts) and item["withdrawn"]["error_type"]=="PermissionError"
            assert not item["withdrawn"]["model"] and not item["withdrawn"]["receiver"]
        else:
            receipts=[item["receipt"]] if item["receipt"] else [];error=item["error"]
            assert item["sends"]==len(receipts) and item["withdrawal"]==dict(refused=True,sends=0)
        tokens=first.tokenize(prompt);limit=item["grant"]["token_budget"]-item["grant"]["output_cap"]
        actual=bool(receipts);assert len(receipts)==int(len(tokens)<=limit)
        if actual:assert receipts[0]["body"]["prompt"]==tokens
        else:assert error=="Context exceeds the authorized token budget"
        if match["parent_sent"]:
            assert prompt==old["prompt"] and actual
            exact+=1
        group=match["group"]
        stats=groups.setdefault(group,Counter())
        stats.update(keys=1,previous_sent=int(match["old_sent"]),parent_sent=int(match["new_sent"]),sent=int(actual),
                     lost=int((match["new_sent"] or match["old_sent"] or match["parent_sent"]) and not actual),
                     gained=int(not match["new_sent"] and actual))
        accepted_031[group]+=int(match["parent_sent"])
        rows.append(dict(raw=pin,previous=match["previous"],parent=candidate,group=group,old_sent=match["old_sent"],
                         parent_sent=match["new_sent"],new_sent=actual,tokens=len(tokens),available=limit,layout=item["rendering"]["layout"]))
    assert len(rows)==21 and sum(accepted_031.values())==exact and len(groups)==4
    return immutable(AREA/"review.json",dict(recalculator=ref(Path(__file__)),source_decoders=[ref(Path(x.__file__)) for x in (first,second)],
        candidate=archive,execution=ref(final),registration=end["registration"],previous_review=ref(second.AREA/"review.json"),
        groups=groups,rows=rows,previously_admitted_031_byte_matches=exact,
        prior_admissions_preserved=not any(x["lost"] for x in groups.values())))


if __name__=="__main__":print(verify())
