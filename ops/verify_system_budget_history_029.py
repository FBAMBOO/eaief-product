"""Trace the three formerly rejected keys to the 024, 025, 028 and 029 receivers and check both controls."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_budget_seal_029 import compact,tokenize
from verify_system_policy_seal import wire
from verify_system_root_causes_025 import immutable
from verify_system_reuse import OUT,checked,digest,read,ref


def verify():
    home=OUT.parent/'remediation-029';replay=read(home/'original/budget-replay.json');reg=read(checked(replay['registration']))
    prior=read(OUT.parent/'remediation-025/review/original-free-recalculation.json')
    histories={a:load(p) for a,p in [('024',prior['controls']),('025',prior['databases'])]}
    gold=read(checked(prior['original_answer']));summaries={a:Counter() for a in ('028','029')};items={};views={}
    for r in replay['rows']:
        a=r['version'];row=read(checked(r['raw']));k=(row['task'],row['variant'],row['seed']);which=r['kind']
        legacy=histories['024'][k][1];pin,previous,_,_=histories['025'][k]
        assert row['parent']['raw_sha256']==pin and row['documents']==previous['evidence']==legacy['evidence'] and row['options']==previous['options']==legacy['options']
        assert row['grant']['choice_options']==row['options'] and row['budget']==r['budget']
        tokens=tokenize(row['prompt']);assert len(tokens)==r['actual_input_tokens']==row['input_tokens']
        delivered=row['delivery'] is not None;assert row['sends']==r['sent']==int(delivered) and row['withdrawal']==dict(refused=True,sends=0)
        if delivered:
            receipt=row['receipt'];body=receipt['body'];d=row['delivery'];response=d['response']
            assert body['prompt']==tokens and body['seed']==k[2] and digest(wire(body))==receipt['sha256']==d['body_sha256']
            assert len(tokens)==response['tokens_evaluated']==d['input_tokens'] and len(tokens)+body['n_predict']<=row['budget'] and body['n_predict']==2
            assert 0<response['tokens_predicted']<=2 and response['content'].strip() in ('A','B','C')
        else:assert row['receipt'] is None and row['error']=='Context exceeds the authorized token budget'
        vkey=(which,k[2]);views[a,vkey]=row
        stats=summaries[a];stats[which+('_sent' if delivered else '_refused')]+=1;stats['withdrawals_refused']+=1
        if which=='original_rejected':
            assert k[0:2]==('T-AC-18','D_no_compression') and row['budget']==1024 and previous['delivery'] is None and previous['submitted_tokens']==1057
            before=legacy['delivery'];entry=items.setdefault(k[2],dict(original_answer=gold[k[0]][str(k[2])],
                observed_024=dict(sent=True,input_tokens=before['input_tokens'],choice=before['response']['content'].strip()),observed_025=dict(sent=False,input_tokens=previous['submitted_tokens'])))
            entry['observed_'+a]=dict(sent=delivered,input_tokens=len(tokens),choice=(row['delivery']['response']['content'].strip() if delivered else None))
    assert len(views)==18 and set(items)=={42,43,44}
    for key in {k for _,k in views}:
        l=views['028',key];r=views['029',key];normal,original,overflow=[key[0]==n for n in ('ordinary','original_rejected','true_overflow')]
        assert any([normal,original,overflow]) and l['documents']==r['documents'] and l['options']==r['options']
        if original:
            assert r['prompt']==compact(l['prompt']) and r['rendering']==dict(layout='compact',full_tokens=1057,compact_tokens=1019)
            assert r['delivery']['response']['content'].strip()==items[key[1]]['original_answer'] and l['delivery'] is None
        else:
            assert l['prompt']==r['prompt'] and bool(l['delivery'])==bool(r['delivery'])==normal
            if normal:assert l['receipt']['body']==r['receipt']['body']
    return immutable(home/'review/original-independent.json',dict(program=ref(Path(__file__).resolve()),registration=replay['registration'],
        producer=ref(home/'original/budget-replay.json'),raw_024_025=ref(OUT.parent/'remediation-025/review/original-free-recalculation.json'),
        builds=reg['builds'],total=summaries,formerly_rejected=items,
        scope='Three specific original free-budget inputs, with three ordinary and three true-overflow controls for each tested archive. No full 029 population inference.'))


if __name__=='__main__':print(verify())
