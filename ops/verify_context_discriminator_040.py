"""Distinguish attested package provenance from independently available structured business assertions."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/context-metadata"


def flatten(obj,path=()):
    if isinstance(obj,dict) and obj:
        return {k:v for name,item in obj.items() for k,v in flatten(item,(*path,name)).items()}
    if isinstance(obj,list) and obj:
        return {k:v for i,item in enumerate(obj) for k,v in flatten(item,(*path,str(i))).items()}
    return {"/".join(path):obj}


def scan():
    ep=ref(AREA/"end.json");end=read(checked(ep));reg=read(checked(end["registration"]))
    assert reg["verifier"]==ref(Path(__file__).resolve()) and reg["program"]!=reg["verifier"]
    inputs=read(checked(reg["inputs"]));grade=read(checked(reg["original"]));original_keys={}
    for mode,g in grade["regimes"].items():
        for k,(h,r,_,_) in load(g["evidence"]).items():original_keys[mode,*k]=(h,r)
    groups={};counters={};all_rows=[];outcomes={};codes={}
    for support in end["observations"]:
        g=read(checked(support));mode=g["group"];assert mode not in groups and not g["model_sends"] and g["registration"]==end["registration"]
        source=inputs["anchors"].get(mode,inputs["fresh"].get(mode))
        expected={r["id"]:r for r in source}
        assert len(expected)==len(g["rows"]) and {r["task"] for r in g["rows"]}==set(expected)
        groups[mode]=g["rows"];counters[mode]=len(expected)
        for r in g["rows"]:
            t=r["task"];x=expected[t];ctx=r["context"];gate=r["gate"];[doc]=r["documents"]
            assert reg["registered_at"]<=r["started"]<=r["ended"]<=end["finished"]
            assert doc["kind"]=="value" and doc["approved"] and doc["source_ref"]["id"]==t+"/item-0"
            assert all(doc[k]==v for k,v in x["doc"].items())
            assert ctx["information_refs"]==ctx["pinned_refs"]==[doc["source_ref"]] and ctx["evidence_refs"]==[doc["evidence_ref"]]
            assert doc["evidence_ref"]["id"]==doc["source_sha256"] and doc["source_snapshot"]==ctx["snapshot_vector"][0]["watermark"]
            assert r["semantic"]==ctx["compression"]["semantic_sha256"] and ctx["gate_ref"]["id"]==gate["source_sha256"]
            assert gate["decision"]=="Ready" and gate["binding"]["purpose"]=="analysis"
            assert ctx["visibility"]["destination"]=="SIM-local-model" and ctx["scope"]["purpose"]=="analysis"
            for name in ("policy_decision_refs","tool_refs","conflict_refs","unresolved_gap_refs","assumptions"):assert ctx[name]==[]
            assert not r["registered_business_bindings"] and ctx["budget"]["tool_calls"]==0
            if mode in inputs["anchors"]:
                task,arm=t.rsplit(".",1)
                old,prior=original_keys[mode,task,arm,x["seed"]]
                assert old==x["original"] and r["prompt_sha256"]==x["original_prompt"]==sha256(prior["prompt"].encode()).hexdigest()
                assert prior["options"]==x["options"] and prior["evidence"][0]["text"]==doc["text"]
            else:
                first,*extra=doc["text"].splitlines()
                assert first.startswith("Register observation: ")
                observation=json.loads(first.split(": ",1)[1]);assert observation["result"]=="passed"
                op="release for stamping" if t=="press" else "carry the calibration"
                independent=[json.loads(line.split(": ",1)[1]) for line in extra]
                applicable=[e["disposition"] for e in independent if e["subject"]==observation["subject"] and e["operation"]==op]
                assert len(applicable)<=1
                outcomes[t,mode]=applicable[0] if applicable else "unestablished"
                flat=flatten(dict(context=ctx,documents=r["documents"],gate=r["gate"],business_bindings=r["registered_business_bindings"]))
                codes[t,mode]=flat
            all_rows.append((mode,t))
    assert counters==dict(fixed=8,free=8,matched=2,opposed=2,unlinked=2,absent=2)
    diagnostics={}
    for t in ("press","edition"):
        states=("matched","opposed","unlinked","absent")
        assert [outcomes[t,s] for s in states]==["endorsed","rejected","unestablished","unestablished"]
        series=[codes[t,s] for s in states]
        assert all(r.keys()==series[0].keys() for r in series)
        changed=[k for k in sorted(series[0]) if any(row[k]!=series[0][k] for row in series[1:])]
        opaque=[];other=[]
        for k in changed:
            if k=="documents/0/text":continue
            if all(isinstance(r[k],str) and re.fullmatch(r"(sha256:)?[0-9a-f]{64}",r[k]) for r in series):opaque.append(k)
            else:other.append(k)
        assert "documents/0/text" in changed and "documents/0/source_sha256" in opaque
        diagnostics[t]=dict(material_states={s:outcomes[t,s] for s in states},non_hash_and_non_text_changes=other,changed_digest_fields=opaque,
            source_id=series[0]["documents/0/source_ref/id"],actual_context_fields=sorted(groups["matched"][0]["context"]))
    no_discriminator=all(not x["non_hash_and_non_text_changes"] for x in diagnostics.values())
    with ZipFile(checked(reg["package"])) as z:
        member="src/eaief/context/__init__.py";code=z.read(member)
        assert b'policy_decision_refs=[]' in code and b'if strategy=="policy_scope"' in code and b'if "rate_comparison" in grant' in code
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),registration=end["registration"],raw=ep,
        cases=counters,original_prompt_byte_matches=16,paired_evidence_families=diagnostics,
        status="NO_STRUCTURED_DISCRIMINATOR" if no_discriminator else "INSPECT_DIFFERING_TYPED_FIELDS",
        eligible_for_7b=False,model_sends=0,source_member=dict(package=reg["package"],member=member,sha256=sha256(code).hexdigest()),
        scope="Audits the ordinary full structured-choice path and the supplied value-only sources. A source record may state a fact in text, but validating source identity and access by itself cannot decide the applicability or status of that fact. Separate typed operations require separate bound inputs."))


if __name__=="__main__":print(scan())
