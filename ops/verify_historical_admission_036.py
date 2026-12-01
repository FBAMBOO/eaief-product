"""Reopen all 41 normal 036 requests, withdrawals and native bodies against the registered 034 inputs."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_dictionary_admission_034 import parse
from verify_merge_historical_admission import FIELDS
from verify_system_literal_gate_030 import MODEL,vocabulary,literal_ids,decode
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent;AREA=BASE/'remediation-036/historical-admission'


def normalized(row,q):
    prompt=row['prompt'];doc,=row['documents']
    if row['rendering']['layout']=='full' and '\n' in doc['text']:
        lead,body=prompt.split('<|im_start|>user\n',1)
        if body.startswith('Authorized records:\n'):
            a,options=body.rsplit('\nOptions:\n',1)
            records,question=a.rsplit('\nQuestion:\n',1)
            prompt=lead+'<|im_start|>user\nQuestion:\n'+question+'\n'+records+'\nOptions:\n'+options
    return parse(prompt,doc,q['question'],q['options'])


def verify():
    seal=ref(AREA/'end.json');end=read(checked(seal));plan=read(checked(end['registration']));new=read(checked(end['raw']))
    archive=ref(BASE/'release-036/candidate/EAIEF-REF.zip');assert plan['candidate']==new['candidate']==archive
    before=read(checked(plan['parent']));old=read(checked(before['raw']));parent=read(checked(before['registration']))
    assert old['candidate']==parent['candidate']==ref(BASE/'release-034/candidate/EAIEF-REF.zip')
    assert checked(plan['public']).read_bytes()==checked(parent['public']).read_bytes() and checked(plan['driver']) and checked(plan['worker'])
    qmap=lambda items:{(x['group'],*x['key']):x for x in items}
    public=qmap(read(checked(plan['public'])));previous=qmap(old['observations']);current=qmap(new['observations'])
    assert set(public)==set(previous)==set(current) and len(new['observations'])==len(current)==41
    prior_report=ref(BASE/'remediation-034/review/historical-admission.json')
    assert read(checked(prior_report))['formal_candidate']==old['candidate']
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==old['weights']==new['weights']
    vocab=vocabulary(MODEL);groups={};details=[];outcomes=Counter()
    for key,q in public.items():
        r=current[key];prev=previous[key]
        assert plan['registered_at']<=r['started']<=r['finished']<=end['finished']
        assert r['documents']==prev['documents'] and len(r['documents'])==1 and {k:r['documents'][0][k] for k in FIELDS}==q['record']
        grant=r['grant'];assert grant==prev['grant'] and grant['choice_options']==q['options'] and grant['token_budget']==q['available']+2
        assert grant['output_cap']==2 and grant['model_options']==dict(seed=q['seed'],temperature=0,grammar='root ::= [ABC]',stop=['\n'])
        route=normalized(r,q);ids=literal_ids(r['prompt'])
        assert decode(ids,vocab)==r['prompt'].encode() and len(ids)==r['input_tokens']
        active=r['initial'];withdraw=r['withdrawn'];was=bool(prev['initial']['receiver']);sent=bool(active['receiver'])
        assert len(active['receiver'])==len(active['native'])==int(sent)
        withdrawal_ok=withdraw.get('error_type')=='PermissionError' and not withdraw['receiver'] and not withdraw['native']
        s=groups.setdefault(key[0],Counter());c=Counter(n=1,prior_sent=int(was),sent=int(sent),denied=int(not sent),
            previously_sent_lost=int(was and not sent),previously_refused_now_sent=int(not was and sent),withdrawn_zero=int(withdrawal_ok),
            same_route=int(r['rendering']['layout']==prev['rendering']['layout']),sources_equal=1,prompt_changed=int(r['prompt']!=prev['prompt']))
        if sent:
            receiver,=active['receiver'];native,=active['native'];d=active['delivery'];res=d['response'];body=receiver['body']
            assert body==dict(prompt=ids,n_predict=2,cache_prompt=False,**grant['model_options'])
            assert d['body_sha256']==native['sha256']==receiver['sha256']==digest(wire(body))
            assert res['prompt']==r['prompt'] and res['tokens_evaluated']==len(ids) and Path(res['model']).samefile(MODEL)
            assert 0<res['tokens_predicted']<=2 and res['content'].strip() in ('A','B','C')
            c.update(oversize_posts=int(len(ids)>q['available']),native_truncated=int(res['truncated']),input_tokens=len(ids),
                output_tokens=res['tokens_predicted'],changed_answer=int(was and res['content'].strip()!=prev['initial']['delivery']['response']['content'].strip()))
        else:
            assert active['error_type']=='ValueError' and active['error']=='Context exceeds the authorized token budget'
            assert all(n>q['available'] for field,n in r['rendering'].items() if field.endswith('_tokens') and type(n) is int)
        s.update(c);outcomes.update(c)
        details.append(dict(group=q['group'],key=q['key'],origin=q['origin'],input_tokens=len(ids),grant=grant['token_budget'],
            route=route,selected_layout=r['rendering']['layout'],sent=sent,prior_sent=was,withdrawn_zero=withdrawal_ok,
            native_ids_sha256=digest(wire(ids)),started=r['started'],ended=r['finished']))
    criteria=dict(all_admissions_preserved=outcomes['previously_sent_lost']==0,true_overflow_rejected=outcomes['previously_refused_now_sent']==0,
        sends_within_budget=outcomes['oversize_posts']==0,no_native_truncation=outcomes['native_truncated']==0,
        all_withdrawals_zero=outcomes['withdrawn_zero']==41)
    return immutable(BASE/'remediation-036/review/historical-admission.json',dict(program=ref(Path(__file__).resolve()),candidate=archive,prior=old['candidate'],
        registration=end['registration'],sealed=seal,raw=end['raw'],comparison=prior_report,groups=groups,totals=outcomes,
        checks=criteria,passed=all(criteria.values()),observations=details,scope='39 previously registered historical admission requests and two fixed controls, all followed by actual authorization withdrawal. Decision changes are descriptive on this input panel.'))


if __name__=='__main__':print(verify())
