"""Verify the prospective whole-block intervention and score the 036 frozen business gate."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_gate_031 as original
from verify_system_retrieval_gate_034 import inspect as parent_parser
from verify_system_original_quality_025 import load
from verify_system_literal_gate_030 import MODEL,vocabulary,literal_ids,native
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-036'
USER='<|im_end|>\n<|im_start|>user\n'
ROWS='Authorized records:\nSource text:\n'
NOTE=' Use each record only for the facts or scope it establishes.'


def expected_swap(prompt):
    head,user=prompt.split(USER)
    if not head.endswith(NOTE) or not user.startswith('Question:\n') or '\n'+ROWS not in user:
        return prompt
    question,rest=user.split('\n'+ROWS,1);records,tail=rest.rsplit('\nOptions:\n',1)
    return head+USER+ROWS+records+'\n'+question+'\nOptions:\n'+tail


def inspect(v,prompt,doc,question,options):
    if v not in ('035','036'):return parent_parser(v,prompt,doc,question,options)
    head,user=prompt.split(USER)
    if v=='036' and head.endswith(NOTE) and user.startswith(ROWS):
        text,tail=user.rsplit('\nOptions:\n',1);record,quoted=text.rsplit('\nQuestion:\n',1)
        canonical=head+USER+'Question:\n'+quoted+'\n'+record+'\nOptions:\n'+tail
        assert expected_swap(canonical)==prompt
        parent_parser('034',canonical,doc,question,options)
        return 'records_first_full'
    return parent_parser('034',prompt,doc,question,options)


def verify():
    file=BASE/'gate/end.json';end=read(file);plan=read(checked(end['registration']))
    previous=ref(OUT.parent/'remediation-035/gate/end.json');prior=read(checked(previous))
    assert plan['candidate']==end['candidate']==ref(OUT.parent/'release-036/candidate/EAIEF-REF.zip')
    assert plan['sources']==read(checked(prior['registration']))['sources'] and plan['parent_protocol']==prior['registration']
    assert plan['seeds']==list(original.SEEDS) and set(plan['arms'])==set(original.ARM)
    for k in ('driver','native_driver','source_execution','source_builder'):checked(plan[k])
    with MODEL.open('rb') as f:weights=file_digest(f,'sha256').hexdigest()
    assert weights==read(checked(plan['sources']['fixed']['parent']))['model_sha256']
    previous_functions=original.inspect_prompt,original.native_tokens
    original.inspect_prompt,original.native_tokens=inspect,literal_ids
    try:regimes={m:original.regime(m,plan,end,'036') for m in original.MODES}
    finally:original.inspect_prompt,original.native_tokens=previous_functions
    vocab=vocabulary(MODEL);stats={};items=[]
    for m in original.MODES:
        current=load(end['regimes'][m]['rows']);parent=load(prior['regimes'][m]['rows']);assert set(current)==set(parent)
        c=Counter()
        for k,(h,r,_,_) in current.items():
            ref_hash,old,_,_=parent[k];same=all(r[n]==old[n] for n in ('options','evidence','operations','source_length','source_pins'))
            assert same and r['prompt']==expected_swap(old['prompt'])
            encoded=native('literal',r,vocab);assert encoded['exact']
            actual=r['receipt']['body'];before=old['receipt']['body'];assert all(actual[n]==before[n] for n in actual if n!='prompt')
            changed=old['prompt']!=r['prompt'];unchanged_decision=old['delivery']['response']['content']==r['delivery']['response']['content']
            if not changed:assert before==actual and unchanged_decision
            c.update(n=1,source=int(same),prompt=int(not changed),ordered_blocks_changed=int(changed),receipt_body=int(before==actual),
                     decision=int(unchanged_decision),literal_utf8=int(encoded['exact']),sent=int(encoded['sent']),untruncated=int(not r['delivery']['response']['truncated']))
            items.append(dict(mode=m,task=k[0],arm=k[1],seed=k[2],ordered_blocks_changed=changed,wire=encoded,raw=h,parent_raw=ref_hash))
        stats[m]=c
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(original.__file__)),parent_parser=ref(Path(__file__).with_name('verify_system_retrieval_gate_034.py')),
        sealed=ref(file),registration=end['registration'],candidate=plan['candidate'],registered_at=plan['registered_at'],completed_at=end['finished'],
        model_sha256=weights,margin=-.05,regimes=regimes,all_noninferior=all(r['noninferior'] for r in regimes.values()),
        semantic_parent=previous,semantic_parent_agreement=stats,wire_observations=items,
        scope='Independent original 24 task paired-cluster gate for 036; only the full noncompact multiline question/record block order changes.'))


if __name__=='__main__':print(verify())
