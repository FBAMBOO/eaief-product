"""Independently verify actual native inputs, source reconstruction and both frozen original gates."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_gate_031 as original
from verify_system_retrieval_gate_033 import inspect as earlier
from verify_dictionary_admission_034 import parse as dictionary_or_legacy
from verify_system_literal_gate_030 import native,literal_ids,MODEL,vocabulary
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-034'


def inspect(v,prompt,doc,q,opts):
    if v=='034':return dictionary_or_legacy(prompt,doc,q,opts)
    return earlier(v,prompt,doc,q,opts)


def verify():
    path=BASE/'gate/end.json';end=read(path);plan=read(checked(end['registration']))
    prev=ref(OUT.parent/'remediation-033/gate/end.json');earlier_end=read(checked(prev))
    assert plan['candidate']==end['candidate']==ref(OUT.parent/'release-034/candidate/EAIEF-REF.zip')
    assert plan['parent_protocol']==earlier_end['registration'] and plan['sources']==read(checked(earlier_end['registration']))['sources']
    proto=read(checked(plan['sources']['fixed']['parent']))
    with MODEL.open('rb') as f:model=file_digest(f,'sha256').hexdigest()
    assert model==proto['model_sha256'] and plan['seeds']==list(original.SEEDS) and set(plan['arms'])==set(original.ARM)
    for field in ('driver','native_driver','source_execution','source_builder'):checked(plan[field])
    old=original.inspect_prompt,original.native_tokens
    original.inspect_prompt,original.native_tokens=inspect,literal_ids
    try:regimes={mode:original.regime(mode,plan,end,version='034') for mode in original.MODES}
    finally:original.inspect_prompt,original.native_tokens=old
    matched={};by_key=[];vocab=vocabulary(MODEL)
    for m in original.MODES:
        a=load(earlier_end['regimes'][m]['rows']);b=load(end['regimes'][m]['rows']);assert set(a)==set(b)
        eq=Counter()
        for k in b:
            old_sha,older,_,_=a[k];sha,r,_,_=b[k]
            bytecheck=native('literal',r,vocab);same_source=all(r[f]==older[f] for f in ('evidence','options','source_pins','operations','source_length'))
            same_body=bool(older['receipt'] and r['receipt'] and older['receipt']['body']==r['receipt']['body'])
            same_answer=bool(older['delivery'] and r['delivery'] and older['delivery']['response']['content']==r['delivery']['response']['content'])
            eq.update(n=1,source=int(same_source),prompt=int(r['prompt']==older['prompt']),receipt_body=int(same_body),decision=int(same_answer),
                      literal_utf8=int(bytecheck['exact']),sent=int(bytecheck['sent']),untruncated=int(bool(r['delivery']) and not r['delivery']['response']['truncated']))
            by_key.append(dict(mode=m,task=k[0],arm=k[1],seed=k[2],native=bytecheck,parent_raw=old_sha,raw=sha))
        matched[m]=eq
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(original.__file__)),
        byte_verifier=ref(Path(__file__).with_name('verify_system_literal_gate_030.py')),vocabulary_decoder=ref(Path(__file__).with_name('verify_system_native_render_bytes.py')),
        sealed=ref(path),registration=end['registration'],candidate=plan['candidate'],registered_at=plan['registered_at'],completed_at=end['finished'],
        model_sha256=model,margin=-.05,regimes=regimes,all_noninferior=all(r['noninferior'] for r in regimes.values()),
        semantic_parent=prev,semantic_parent_agreement=matched,wire_observations=by_key,scope='Frozen two-regime 24-task original paired gate on packaged candidate and actual source/native receiver; separate from engineering fidelity.'))


if __name__=='__main__':print(verify())
