"""Independently reconstruct sources and compare actual budget decisions with both earlier builds."""
from collections import Counter
from pathlib import Path
import json
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_retrieval_budget_031 as previous
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=previous.BASE/"remediation-032/budget"


def unpack(prompt):
    records=prompt.split("Authorized records:\n",1)[1].split("\nQuestion:\n",1)[0]
    if not records.startswith("Source attributes: "):
        return json.loads(records)
    header,*lines=records.split("\n")
    attrs=json.loads(header.removeprefix("Source attributes: "))
    assert "text" not in attrs and lines.count("Source observations:")==1
    split=lines.index("Source observations:")
    notes=lines[1:split] if split else []
    if split:
        assert lines[0]=="Retrieval notes:"
        assert notes and all(x.startswith(("| Session history:","| Coverage:")) for x in notes)
    facts=lines[split+1:]
    assert not facts or not facts[0].startswith(("| Session history:","| Coverage:"))
    assert all(line.startswith("| ") for line in facts)
    escaped="\n".join(line[2:] for line in notes+facts)
    escapes={"\\":"\\","r":"\r","u003c":"<","u003e":">"}
    return dict(attrs,text=re.sub(r"\\(\\|r|u003c|u003e)",lambda m:escapes[m[1]],escaped))


def verify():
    end_file=AREA/"end.json";end=read(end_file);plan=read(checked(end["registration"]))
    assert plan["archives"]["032"]==ref(previous.BASE/"release-032/candidate/EAIEF-REF.zip")
    assert plan["registered_at"]<=end["started"]<=end["finished"]
    old=previous.BASE/"remediation-029"
    mid=previous.BASE/"remediation-031/budget"
    groups={};rows=[]
    for pin in end["raw"]:
        path=checked(pin);item=read(path)
        if "id" in item:
            name=path.name
            ancestor=old/"review/near-limit-native/raw"/name.replace("032-","029-",1)
            parent=mid/"raw"/name.replace("032-","031-",1)
            group="published_boundary"
            sent=lambda row:bool(row["initial"].get("receipt"))
            receipts=item["initial"]["receiver"]
            assert bool(item["initial"]["model"])==bool(receipts)
            assert not item["withdrawn"]["receiver"] and not item["withdrawn"]["model"]
            assert item["withdrawn"]["error_type"]=="PermissionError"
            error=item["initial"].get("error")
        else:
            ancestor=old/"original/029"/path.name
            parent=mid/"031"/path.name
            group="ordinary" if item["variant"]=="D_full" else "long_original" if item["budget"]==1024 else "small_budget"
            sent=lambda row:bool(row["sends"])
            receipts=[item["receipt"]] if item["receipt"] else []
            assert item["withdrawal"]==dict(refused=True,sends=0)
            error=item["error"]
        prior=read(ancestor);intermediate=read(parent)
        for field in ("documents","grant"):
            assert item[field]==prior[field]==intermediate[field]
        for row in (prior,intermediate):
            assert row["prompt"].split("\nOptions:\n")[-1]==item["prompt"].split("\nOptions:\n")[-1]
        [doc]=item["documents"]
        assert unpack(item["prompt"])=={k:doc[k] for k in previous.FIELDS}
        tokens=previous.tokenize(item["prompt"])
        available=item["grant"]["token_budget"]-item["grant"]["output_cap"]
        was,middle,actual=map(sent,(prior,intermediate,item))
        assert actual==(len(tokens)<=available) and len(receipts)==int(actual)
        if actual:
            assert receipts[0]["body"]["prompt"]==tokens
        else:
            assert error=="Context exceeds the authorized token budget"
        group_counts=groups.setdefault(group,Counter())
        group_counts.update(keys=1,previous_sent=int(was),parent_sent=int(middle),sent=int(actual),
            lost=int(was and not actual),gained=int(actual and not was),restored_since_031=int(was and not middle and actual))
        rows.append(dict(raw=pin,previous=ref(ancestor),parent=ref(parent),group=group,old_sent=was,parent_sent=middle,
                         new_sent=actual,tokens=len(tokens),available=available,layout=item["rendering"]["layout"]))
    assert len(rows)==21 and len(groups)==4
    return immutable(AREA/"review.json",dict(recalculator=ref(Path(__file__).resolve()),shared_tokenizer=ref(Path(previous.__file__)),
        execution=ref(end_file),registration=end["registration"],candidate=plan["archives"]["032"],groups=groups,rows=rows,
        prior_admissions_preserved=not any(group["lost"] for group in groups.values())))


if __name__=="__main__":print(verify())
