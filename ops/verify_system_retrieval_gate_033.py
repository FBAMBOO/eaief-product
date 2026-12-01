"""Check the merge's native 288 decisions against the frozen gate and the source semantic parent."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_gate_031 as original
from verify_system_retrieval_gate_032 import inspect as second,previous_parser
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033'


def inspect(version,prompt,doc,q,options):
    if version!='033':return second(version,prompt,doc,q,options)
    if 'Authorized records:\nSource text:\n' in prompt:
        previous_parser('031',prompt,doc,q,options)
        return '031_compact' if 'Letter only.' in prompt.split('<|im_end|>',1)[0] else '031_full'
    return second('032',prompt,doc,q,options)


def verify():
    path=BASE/'gate/end.json';end=read(path);plan=read(checked(end['registration']))
    assert plan['candidate']==end['candidate']==ref(OUT.parent/'release-033/candidate/EAIEF-REF.zip')
    assert plan['parent_protocol']==ref(OUT.parent/'remediation-032/gate/registration.json')
    for field in ('driver','native_driver','source_execution','source_builder'):checked(plan[field])
    proto=read(checked(plan['sources']['fixed']['parent']))
    with original.MODEL.open('rb') as f:model=file_digest(f,'sha256').hexdigest()
    assert plan['seeds']==list(original.SEEDS) and set(plan['arms'])==set(original.ARM) and model==proto['model_sha256']
    original.inspect_prompt=inspect
    try:regimes={mode:original.regime(mode,plan,end,version='033') for mode in original.MODES}
    finally:original.inspect_prompt=previous_parser
    prior_end=ref(OUT.parent/'remediation-031/gate/end.json');prior=read(checked(prior_end))
    matched={}
    for mode in original.MODES:
        a=load(prior['regimes'][mode]['rows']);b=load(end['regimes'][mode]['rows']);assert set(a)==set(b)
        eq=Counter()
        for key in b:
            old,new=a[key][1],b[key][1]
            eq.update(n=1,source=int(all(old[k]==new[k] for k in ('source_pins','operations','evidence','options','source_length'))),
                      prompt=int(old['prompt']==new['prompt']),receipt_body=int(old['receipt']['body']==new['receipt']['body']),
                      decision=int(old['delivery']['response']['content']==new['delivery']['response']['content']))
        matched[mode]=dict(eq)
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(original.__file__)),
        parser_parent=ref(Path(__file__).with_name('verify_system_retrieval_gate_032.py')),candidate=plan['candidate'],
        registration=end['registration'],sealed=ref(path),registered_at=plan['registered_at'],completed_at=end['finished'],
        model_sha256=model,margin=-.05,regimes=regimes,all_noninferior=all(s['noninferior'] for s in regimes.values()),
        semantic_parent=prior_end,semantic_parent_agreement=matched,scope='Original 24-task, three-seed two-budget paired gate; real raw receipt and source equivalence to 031.'))


if __name__=='__main__':print(verify())
