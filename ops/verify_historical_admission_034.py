"""Independently reconcile the real 034 boundary calls with the original grants and qualified subject."""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_dictionary_choice_033 as dictionary
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

census=dictionary.study.census
AREA=census.BASE.parent/"remediation-034/historical-admission"


def verify():
    end_file=AREA/"end.json";end=read(end_file);plan=read(checked(end["registration"]))
    raw=read(checked(end["raw"]));pilot=read(checked(plan["pilot_qualification"]))
    pe=read(checked(pilot["native"]));pr=read(checked(pe["registration"]));historical=read(checked(pe["raw"]))
    assert plan["candidate"]==raw["candidate"]==ref(census.BASE.parent/"release-034/candidate/EAIEF-REF.zip")
    assert plan["pilot_candidate"]==pilot["candidate"] and pilot["eligible_for_independent_holdout"]
    assert checked(plan["public"]).read_bytes()==checked(pr["public"]).read_bytes()
    assert checked(plan["driver"]) and checked(plan["worker"]) and pe["finished"]<=plan["registered_at"]<=end["finished"]
    assert raw["weights"]==historical["weights"]
    with ZipFile(checked(plan["candidate"])) as main,ZipFile(checked(plan["pilot_candidate"])) as previous:
        members={k:main.read(k)==previous.read(k) for k in plan["matched_members"]}
        assert all(members.values())
        for member,s in plan["matched_members"].items():assert sha256(main.read(member)).hexdigest()==s["official"]==s["pilot"]
    originals={(g,*key):(h,q,docs,choices,available,receipt) for g,key,h,q,docs,choices,available,_,receipt in census.inputs() if not g.startswith("original_")}
    known={(r["group"],*r["key"]):r for r in historical["observations"]}
    public={(r["group"],*r["key"]):r for r in read(checked(plan["public"]))}
    assert len(known)==len(public)==41 and len(originals)==39
    vocab=vocabulary(census.MODEL);groups=defaultdict(Counter);seen=set();timing_changes=0;details=[]
    for x in raw["observations"]:
        g=x["group"];key=g,*x["key"];prior=known[key];q=public[key]
        assert key not in seen;seen.add(key)
        assert plan["registered_at"]<=x["started"]<=x["finished"]<=end["finished"] and prior["finished"]<x["started"]
        for field in ("grant","documents","prompt","rendering","input_tokens"):
            assert x[field]==prior[field]
        grant=x["grant"];limit=grant["token_budget"]-grant["output_cap"]
        assert limit==q["available"] and grant["output_cap"]==2 and grant["choice_options"]==q["options"]
        assert grant["model_options"]==dict(seed=q["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        old=None
        if g!="new":
            h,question,docs,choices,n,old=originals[key]
            assert (h,question,choices,n)==(q["origin"],q["question"],q["options"],limit)
            assert all(x["documents"][0][k]==docs[0][k]==q["record"][k] for k in census.FIELDS)
        assert len(x["documents"])==1
        _,_,n,ids_sha,zipped=census.measure(("actual",x["prompt"],"literal"));ids=json.loads(census.zlib.decompress(zipped))
        assert decode(ids,vocab)==x["prompt"].encode() and n==x["input_tokens"]
        if x["rendering"]["layout"]=="framed":
            assert dictionary.unpack(x["prompt"])==([census.wire(q["record"]).decode()],q["question"],q["options"])
        now=x["initial"];was=prior["initial"];withdraw=x["withdrawn"];sent=bool(now["receiver"]);s=groups[g]
        assert sent==bool(was["receiver"])==(n<=limit) and len(now["native"])==len(now["receiver"])==int(sent)
        assert (x["rendering"]["layout"] if sent else None)==q["expected_route"]
        assert withdraw["error_type"]=="PermissionError" and not withdraw["receiver"] and not withdraw["native"]
        s.update(cases=1,sent=int(sent),denied=int(not sent),withdrawn=1,originally_admitted=int(bool(old)),
                 original_admissions_lost=int(bool(old) and not sent),newly_admitted=int(old is None and sent and g!="new"),
                 framed=int(sent and x["rendering"]["layout"]=="framed"))
        if sent:
            [rcpt]=now["receiver"];[post]=now["native"];resp=now["delivery"]["response"];previous=was["delivery"]["response"]
            assert rcpt==was["receiver"][0] and rcpt["body"]==dict(prompt=ids,cache_prompt=False,n_predict=2,**grant["model_options"])
            assert rcpt["sha256"]==census.digest(census.wire(rcpt["body"]))==post["sha256"]==now["delivery"]["body_sha256"]
            assert Path(resp["model"]).samefile(census.MODEL) and resp["prompt"]==x["prompt"] and resp["tokens_evaluated"]==n
            assert 0<resp["tokens_predicted"]<=2 and not resp["truncated"] and resp["content"].strip() in list("ABC")
            assert resp["generation_settings"]==previous["generation_settings"]
            timing_changes+=int(resp["timings"]!=previous["timings"])
            s["selection_matches_pilot"]+=int(resp["content"]==previous["content"])
        else:
            assert now["error_type"]=="ValueError" and now["error"]=="Context exceeds the authorized token budget"
            assert all(v>limit for k,v in x["rendering"].items() if k.endswith("_tokens") and isinstance(v,int))
        details.append(dict(group=g,key=q["key"],origin=q["origin"],grant=limit+2,native_ids_sha256=ids_sha,tokens=n,
            prompt_sha256=census.digest(x["prompt"].encode()),selected_layout=x["rendering"]["layout"],sent=sent,
            withdrawal_native_posts=0,observed_start=x["started"],observed_end=x["finished"]))
    assert seen==public.keys() and timing_changes>0
    new={(tuple(r["key"]),r["selected_layout"],r["sent"]) for r in details if r["group"]=="new"}
    assert (("new-single-line",),"framed",True) in new and any(k==("new-genuine-overflow",) and not s for k,_,s in new)
    return immutable(AREA/"independent-review.json",dict(verifier=ref(Path(__file__)),execution=ref(end_file),candidate=plan["candidate"],
        pilot_scope=plan["pilot_qualification"],same_members=members,registration=end["registration"],groups=groups,rows=details,
        native_keys=len(details),withdrawals=len(details),actual_receipts_with_new_model_timings=timing_changes,
        prior_legitimate_requests_preserved=not any(x["original_admissions_lost"] for x in groups.values()),
        scope="Fresh formal-034 ordinary receiver executions. Existing and new admission, literal-byte fidelity, option and source recovery, refusal and withdrawal. No overall noninferiority or new holdout claim."))


if __name__=="__main__":print(verify())
