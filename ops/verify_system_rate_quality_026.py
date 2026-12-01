"""Independently parse the public ledgers and score native selections after the prediction seal."""
from collections import Counter,defaultdict
from fractions import Fraction
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import numpy as np
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_rate_run_026 import ARMS,RUN,write,now
from verify_system_rate_seal_026 import AAD,BASE,KEY,PANEL,FIELDS,GROUPS
from verify_system_root_causes_025 import immutable
from verify_system_policy_seal import wire
from verify_system_reuse import checked,ref,read,digest


def calculate(q):
    indexed=defaultdict(dict); periods=q['periods'];head=q['heading']+' '
    data=[v[len(head):] for v in q['record'].splitlines() if v.startswith(head)]
    if len(data)!=1:return None
    try:
        for period,group,n,h,r in json.loads(data[0]):
            if period not in periods or group in indexed[period] or type(n) not in (int,float) or type(h) not in (int,float) or h<=0:
                return None
            n=Fraction(str(n));h=Fraction(str(h))
            if abs(n/h-Fraction(str(r)))>Fraction(1,10000):return None
            indexed[period][group]=(n,h)
    except (TypeError,ValueError):return None
    x,y=periods;a,b=indexed[x],indexed[y]
    if not a or set(a)!=set(b):return None
    hours0=sum(v[1] for v in a.values());hours1=sum(v[1] for v in b.values())
    initial=sum(v[0] for v in a.values())/hours0;final=sum(v[0] for v in b.values())/hours1
    within=sum(b[g][1]/hours1*(b[g][0]/b[g][1]-a[g][0]/a[g][1]) for g in a)
    mix=sum(a[g][0]/a[g][1]*(b[g][1]/hours1-a[g][1]/hours0) for g in a)
    delta=final-initial;assert delta==mix+within
    facts=[initial,final,within,mix,delta,(delta/initial if initial else None)]
    return {k:(str(v) if v is not None else None) for k,v in zip(FIELDS,facts)}


def expected(q,facts):
    if facts is None:return 'Keep the comparison unresolved'
    question=q['question']
    if question.startswith('What is the pooled rate for'):
        field='baseline' if question.endswith('for '+q['periods'][0]+'?') else 'current'
    elif 'within-group' in question: field='within'
    elif 'group shares, valued' in question: field='mix'
    elif 'relative change' in question: field='relative_change'
    else: assert 'minus the pooled' in question;field='delta'
    return facts[field] if facts[field] is not None else 'Undefined because the first pooled rate is zero'


def verify():
    sealed=ref(RUN/'sealed.json'); end=read(checked(sealed));reg=read(checked(end['registration']))
    commit=read(checked(reg['commitment']));items=read(checked(reg['public']));qmap={q['id']:q for q in items}
    assert reg['public']==commit['public'] and commit['registered_at']<=reg['registered_at'] and len(qmap)==len(items)==36
    assert checked(reg['program']) and checked(reg['runtime']) and Counter(q['stratum'] for q in items)=={g:9 for g in GROUPS}
    scores=defaultdict(dict);facts={};docs={};guards=Counter();cost=defaultdict(Counter);models=set();budget=True
    for arm in ARMS:
        bundle=read(checked(end['arms'][arm]));assert bundle['candidate']==reg['archives'][arm] and bundle['arm']==arm
        assert reg['registered_at']<=bundle['started_at']<=bundle['ended_at']<=end['sealed_at']
        with ZipFile(checked(bundle['candidate'])) as archive:
            assert all(digest(archive.read(n))==h for n,h in json.loads(archive.read('inventory.json')).items())
        assert len(bundle['raw'])==len({v['path'] for v in bundle['raw']})==36
        for f in bundle['raw']:
            v=read(checked(f));k=v['id'];q=qmap[k];threshold=v['grant']
            assert arm==v['arm'] and arm not in scores[k] and bundle['started_at']<=v['started_at']<=v['ended_at']<=bundle['ended_at']
            assert threshold['choice_options']==q['options'] and threshold['token_budget']==1024 and threshold['output_cap']==2
            wd=v['withdrawal'];guards[arm]+=int(wd['refused'] and wd['before']==wd['after'])
            [doc]=v['documents'];assert doc==docs.setdefault(k,doc) and doc['scope']==k and doc['approved'] and doc['text']==q['record']
            assert q['question'] in v['prompt'] and all(l+'. '+json.dumps(option,ensure_ascii=False) in v['prompt'] for l,option in zip('ABC',q['options']))
            if arm=='026':
                assert threshold['rate_comparison']==dict(heading=q['heading'],periods=q['periods'])
                facts[k]=v['facts'];visible={key:value for key,value in facts[k].items() if key!='witnesses'}
                assert 'Registered group-rate calculation: '+wire(visible).decode() in v['prompt']
            else: assert v['facts'] is None and 'rate_comparison' not in threshold
            if not v.get('delivery'):
                assert v['error'] and not v['received'];scores[k][arm]=None;cost[arm]['missing']+=1;continue
            [seen]=v['received'];d=v['delivery'];rc=v['receiver'];body=seen['body'];resp=seen['response']
            assert seen['task']==rc['task']==k and seen['sha256']==rc['sha256']==d['body_sha256']==digest(wire(body)) and rc['body']==body
            assert resp==d['response'] and body['seed']==42 and body['temperature']==0 and body['grammar']=='root ::= [ABC]' and not body['cache_prompt']
            n=len(body['prompt']);m=resp['tokens_predicted'];assert n==resp['tokens_evaluated']==d['input_tokens']
            budget=bool(budget and n+2<=1024 and 0<m<=2 and body['n_predict']==2 and not resp['truncated'])
            letter=resp['content'].strip();assert letter in ('A','B','C')
            scores[k][arm]=letter;cost[arm].update(calls=1,input_tokens=n,output_tokens=m);models.add(Path(resp['model']))
    assert len(scores)==len(facts)==36 and len(models)==1
    assert all(set(s)==set(ARMS) for s in scores.values())
    with next(iter(models)).open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    answers=PANEL/'opened-oracle.json';released=BASE/'review/release.json'
    if not answers.exists():
        _,key=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0)
        ciphertext=checked(commit['sealed_gold']).read_bytes()
        data=AESGCM(key).decrypt(ciphertext[:12],ciphertext[12:],AAD);assert digest(data)==commit['plaintext_sha256']
        with answers.open('xb') as f:f.write(data)
    assert ref(answers)['sha256']==commit['plaintext_sha256']
    if not released.exists():write(released,dict(opened_at=now(),sealed=sealed,commitment=reg['commitment'],answers=ref(answers)))
    release=read(released);assert release['sealed']==sealed and release['commitment']==reg['commitment'] and release['answers']==ref(answers) and end['sealed_at']<=release['opened_at']
    gold={r['id']:r for r in read(answers)['rows']};factual=Counter();outcomes=defaultdict(list);detail=[];positions=Counter()
    for k,q in qmap.items():
        answer=calculate(q);g=gold[k];label=expected(q,answer);letter='ABC'[q['options'].index(label)];positions[q['stratum'],letter]+=1
        assert g['answer']==label and g['letter']==letter and g['expected']==answer
        seen=facts[k];doc=docs[k]
        if answer is None:
            correct=seen.get('status')=='unresolved' and set(seen)=={'status','reason'} and bool(seen['reason'])
            factual['unresolved_correct']+=int(correct);factual['negative']+=1
        else:
            cites=[dict(source=doc['source_ref'],evidence=doc['evidence_ref'],snapshot=doc['source_snapshot'])]
            correct=all(f in seen and seen[f]==answer[f] for f in FIELDS)
            correct=correct and seen.get('status')=='verified' and seen.get('periods')==q['periods'] and seen.get('witnesses')==cites
            factual['verified_correct']+=int(correct);factual['positive']+=1
        observed={a:scores[k][a]==letter for a in ARMS};outcomes[q['stratum']].append([int(observed[a]) for a in ARMS])
        detail.append(dict(id=k,group=q['stratum'],gold=letter,native=scores[k],expected=answer,observed=seen,factual_correct=correct))
    assert len(positions)==12 and set(positions.values())=={3} and (factual['positive'],factual['negative'])==(27,9)
    rng=np.random.default_rng(9246);draws=np.zeros(10000);per={};total=Counter()
    for group,vec in sorted(outcomes.items()):
        arr=np.asarray(vec);d=arr[:,1]-arr[:,0];draws+=rng.choice(d,size=(10000,len(vec)),replace=True).sum(axis=1)
        per[group]={a:int(n) for a,n in zip(ARMS,arr.sum(axis=0))};total.update(per[group])
    ci=np.quantile(draws/36,[.025,.975],method='linear').tolist()
    guard_ok=all(guards[a]==36 for a in ARMS)
    factual_pass=guard_ok and factual['verified_correct']==27 and factual['unresolved_correct']==9
    superior=bool(min(ci)>0 and guard_ok and budget and all(not cost[a]['missing'] for a in ARMS) and all(v['026']>=v['025'] for v in per.values()))
    return immutable(BASE/'review/blind-recalculation.json',dict(program=ref(Path(__file__).resolve()),archives=reg['archives'],weights=reg['weights'],registration=end['registration'],
        commitment=reg['commitment'],sealed=sealed,release=ref(released),facts=factual,factual_criterion_met=factual_pass,all_withdrawals_refused=guards,
        native_totals=total,by_stratum=per,paired_ci95=ci,paired_delta=(total['026']-total['025'])/36,broad_native_improvement=superior,budget_ok=budget,
        cost=cost,external_model_usd=0,items=detail,scope='Typed source rate facts and bounded selections only; these are distinct measures.'))


if __name__=='__main__':print(verify())
