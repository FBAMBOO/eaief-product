"""Compare every historical source, admission decision and actual 037 model delivery with the frozen reference."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_dictionary_admission_034 import FIELDS
from verify_system_literal_gate_030 import MODEL,vocabulary,decode,literal_ids
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_037 import inspect
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/historical-admission"


def keyed(records):
    rows={(r["group"],*r["key"]):r for r in records}
    assert len(rows)==len(records)==41
    return rows


def verify():
    seal=ref(AREA/"end.json")
    end=read(checked(seal));reg=read(checked(end["registration"]))
    prior_end=read(checked(reg["parent"]))
    prior=read(checked(prior_end["raw"]));raw=read(checked(end["raw"]))
    assert raw["candidate"]==reg["candidate"]==ref(OUT.parent/"release-037/candidate/EAIEF-REF.zip")
    assert prior["candidate"]==ref(OUT.parent/"release-034/candidate/EAIEF-REF.zip")
    assert checked(reg["public"]).read_bytes()==checked(read(checked(prior_end["registration"]))["public"]).read_bytes()
    for name in ("driver","worker","impact"):checked(reg[name])
    with MODEL.open("rb") as inp:assert file_digest(inp,"sha256").hexdigest()==prior["weights"]==raw["weights"]
    vocab=vocabulary(MODEL)
    old,cur,questions=keyed(prior["observations"]),keyed(raw["observations"]),keyed(read(checked(reg["public"])))
    assert old.keys()==cur.keys()==questions.keys()
    stats=Counter();items=[]
    for key,r in cur.items():
        q=questions[key];prev=old[key];grant=r["grant"]
        assert reg["registered_at"]<=r["started"]<=r["finished"]<=end["finished"]
        [doc]=r["documents"]
        assert prev["documents"]==r["documents"] and {f:doc[f] for f in FIELDS}==q["record"]
        assert grant==prev["grant"] and grant["choice_options"]==q["options"] and grant["token_budget"]==q["available"]+2
        options=dict(seed=q["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        assert grant["output_cap"]==2 and grant["model_options"]==options
        route=inspect("037",r["prompt"],doc,q["question"],q["options"])
        ids=literal_ids(r["prompt"])
        assert len(ids)==r["input_tokens"] and decode(ids,vocab)==r["prompt"].encode()
        first=r["initial"];sent=len(first["receiver"]);before=bool(prev["initial"]["receiver"])
        assert sent==len(first["native"])<=1
        wd=r["withdrawn"];clear=wd.get("error_type")=="PermissionError" and not wd["native"] and not wd["receiver"]
        qualified=True
        if sent:
            recv,=first["receiver"];native,=first["native"];delivery=first["delivery"];reply=delivery["response"]
            body=dict(prompt=ids,n_predict=2,cache_prompt=False,**options)
            assert recv["body"]==body and delivery["body_sha256"]==recv["sha256"]==native["sha256"]==digest(wire(body))
            assert reply["prompt"]==r["prompt"] and len(ids)==reply["tokens_evaluated"] and Path(reply["model"]).samefile(MODEL)
            assert 0<reply["tokens_predicted"]<=2 and reply["content"].strip() in ("A","B","C")
            qualified=len(ids)<=q["available"] and not reply["truncated"]
        else:
            qualified=(first.get("error_type")=="ValueError" and len(ids)>q["available"] and all(
                v>q["available"] for name,v in r["rendering"].items() if name.endswith("_tokens") and type(v) is int))
        stats.update(rows=1,sent=sent,after_withdrawal_clear=int(clear),qualified=int(qualified),
                     prior_lost=int(before and not sent),new_admissions=int(sent and not before))
        items.append(dict(key=key,origin=q["origin"],route=route,sent=sent,prior_sent=before,
                          honest_budget=qualified,withdrawal_clear=clear,token_digest=digest(wire(ids))))
    passed=stats["qualified"]==stats["after_withdrawal_clear"]==41 and stats["prior_lost"]==stats["new_admissions"]==0
    return immutable(AREA.parent/"review/historical-admission.json",dict(program=ref(Path(__file__).resolve()),
        candidate=reg["candidate"],registration=end["registration"],sealed=seal,raw=end["raw"],prior=reg["parent"],
        parser=ref(Path(__file__).with_name("verify_system_retrieval_gate_037.py")),counts=stats,passed=passed,rows=items))


if __name__=="__main__":print(verify())
