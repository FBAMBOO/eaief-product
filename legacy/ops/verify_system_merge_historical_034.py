"""Check the 41 formal-installation receipts and compare each fresh delivery against the qualified prototype."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_dictionary_admission_034 import parse
from verify_merge_historical_admission import FIELDS,inputs
from verify_system_literal_gate_030 import MODEL,vocabulary,literal_ids,decode
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-034';AREA=BASE/'historical-admission'
PREVIOUS=OUT.parent/'remediation-033/dictionary-literal-development'


def verify():
    seal=ref(AREA/'end.json');end=read(checked(seal));reg=read(checked(end['registration']));obs=read(checked(end['raw']))
    assert reg['candidate']==obs['candidate']==ref(OUT.parent/'release-034/candidate/EAIEF-REF.zip')
    pilot_review=ref(PREVIOUS/'review/independent-admission.json');pilot=read(checked(pilot_review));prior_end=read(checked(pilot['sealed']))
    prior={tuple([x['group']]+x['key']):x for x in read(checked(prior_end['raw']))['observations']}
    pub={tuple([x['group']]+x['key']):x for x in read(checked(reg['public']))}
    original={(g,*k):(h,available,receipt) for g,k,h,q,docs,opts,available,printed,receipt in inputs() if not g.startswith('original_')}
    assert set(pub)==set(prior) and len(pub)==41 and len(original)==39 and set(original)<=set(pub)
    vocab=vocabulary(MODEL);stats={};details=[];seen=set()
    for row in obs['observations']:
        key=tuple([row['group']]+row['key']);q=pub[key];p=prior[key];assert key not in seen;seen.add(key)
        assert reg['registered_at']<=row['started']<=row['finished']<=end['finished']
        for field in ('prompt','documents','grant','input_tokens','rendering'):assert row[field]==p[field]
        [doc]=row['documents'];assert {n:doc[n] for n in FIELDS}==q['record']
        layout=parse(row['prompt'],doc,q['question'],q['options'])
        ids=literal_ids(row['prompt']);assert len(ids)==row['input_tokens'] and decode(ids,vocab)==row['prompt'].encode()
        g=row['grant'];assert g['token_budget']==q['available']+2 and g['output_cap']==2 and g['choice_options']==q['options']
        w=row['withdrawn'];assert w['receiver']==w['native']==[] and w['error_type']=='PermissionError'
        formal=row['initial'];proto=p['initial'];was_sent=bool(proto['receiver']);sent=bool(formal['receiver'])
        before=key in original and original[key][2] is not None
        if key in original:assert (q['origin'],q['available'])==original[key][:2]
        truncated=False;choice=None
        if sent:
            [r]=formal['receiver'];[n]=formal['native'];delivery=formal['delivery'];body=r['body'];response=delivery['response']
            assert r['sha256']==n['sha256']==delivery['body_sha256']==digest(wire(body)) and body['prompt']==ids
            assert body['seed']==q['seed'] and len(ids)+2<=g['token_budget'] and body['n_predict']==2 and body['temperature']==0
            assert 0<response['tokens_predicted']<=2 and response['tokens_evaluated']==len(ids) and response['prompt']==row['prompt']
            assert Path(response['model']).samefile(MODEL);truncated=response['truncated'];choice=response['content'].strip();assert choice in ('A','B','C')
            if was_sent:assert proto['receiver'][0]['body']==body and proto['delivery']['response']['content']==response['content']
        else:assert formal['receiver']==formal['native']==[] and formal['error_type']=='ValueError' and len(ids)>q['available']
        group=stats.setdefault(key[0],Counter());group.update(n=1,sent=int(sent),prior_admitted=int(before),lost=int(before and not sent),
                             route_changed_vs_trial=int(was_sent!=sent),truncated=int(truncated),withdrawal_zero=1,literal_exact=1,decoded_fields_equal=1)
        details.append(dict(group=key[0],key=q['key'],origin=q['origin'],route=layout,tokens=len(ids),native_sha256=digest(wire(ids)),
            prompt_sha256=digest(row['prompt'].encode()),sent=sent,decision=choice,truncated=truncated,started=row['started'],finished=row['finished']))
    assert seen==set(pub)
    return immutable(BASE/'review/historical-admission.json',dict(program=ref(Path(__file__).resolve()),independent_parser=ref(Path(__file__).with_name('verify_dictionary_admission_034.py')),
        sealed=seal,raw=end['raw'],registration=end['registration'],formal_candidate=reg['candidate'],pilot_review=pilot_review,
        groups=stats,rows=details,all_preserved=all(not (v['lost'] or v['route_changed_vs_trial'] or v['truncated']) for v in stats.values())))


if __name__=='__main__':print(verify())
