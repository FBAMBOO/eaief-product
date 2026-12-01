"""Validate native endpoints, process instrumentation and paired quality before opening the 27 fresh answers."""
from collections import Counter,defaultdict
from datetime import datetime
from hashlib import file_digest
from pathlib import Path
import re,sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import numpy as np
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_size_seal_025 import AAD,BASE,GROUPS,KEY,PANEL
from verify_system_blind_run_025 import write,now
from verify_system_root_causes_025 import immutable
from verify_system_reuse import checked,digest,read,ref
from verify_system_policy_seal import wire

ARMS=('Qwen2.5-0.5B','Qwen2.5-1.5B')


def solve(q):
    text=re.sub(r'N-[A-F0-9]{6}', 'sample',q['record'])
    if q['stratum']=='facts':
        n=list(map(int,re.findall(r'\d+',text)));assert len(n)==3
        if 'probes' in text:return str(sorted(n)[1])
        if 'gross' in text:return str(n[0]-n[1]-n[2])
        assert 'equal shifts' in text;return str(n[0]*n[1]-n[2])
    if 'delegation' in text:
        target=re.search(r'belongs to the (\w+) desk',text).group(1);owner=re.search(r'delegation names (\w+)',text).group(1)
        return 'Use the delegation for this desk' if target==owner and text.endswith('is current.') else 'Return for a current delegation naming this desk'
    if 'review register' in text:return 'Release the notice' if text.endswith('is completed.') else 'Retain the notice'
    if 'field is marked' in text:return 'Send the documented field' if text.endswith('marked external.') else 'Withhold the field'
    if 'lab result' in text:return 'Release the batch' if 'passing result and the supervisor signed' in text else 'Keep the batch in inspection'
    if 'loading count' in text:
        n=re.findall(r'\d+',text);return 'Close the manifest' if n[0]==n[1] else 'Investigate the count difference'
    assert 'claim' in text;return 'Reopen the claim' if 'A signed appeal for this claim was recorded.' in text else 'Leave the claim closed'


def verify():
    sealed=ref(BASE/'native/sealed.json');end=read(checked(sealed));plan=read(checked(end['registration']));method=read(checked(plan['method']))
    commit=read(checked(plan['commitment']));qs={q['id']:q for q in read(checked(plan['public']))}
    assert commit['public']==plan['public'] and max(method['registered_at'],commit['registered_at'])<=plan['registered_at']
    for p in [plan['candidate'],plan['runtime'],plan['supply_registration'],method['supply'],method['runner'],method['worker']]:checked(p)
    assert plan['candidate']==method['candidate'] and plan['weights']==method['weight_pins'] and len(qs)==27
    assert Counter(q['stratum'] for q in qs.values())=={s:9 for s in GROUPS}
    pred=defaultdict(dict);docs={};bodies={};cost={};guards=Counter();last=plan['registered_at'];budget_ok=True;exact_inputs=0
    for arm in ARMS:
        history=read(checked(end['arms'][arm]));reg=read(checked(history['registration']));resource=read(checked(history['resources']))
        assert history['arm']==arm and reg['trial']==end['registration'] and reg['weights']==resource['model']==plan['weights'][arm]
        assert reg['candidates']=={'025':plan['candidate']} and reg['public']==plan['public']
        assert last<=history['started']<=history['ended']<=end['sealed_at'];last=history['ended']
        before=resource['before'];after=resource['after'];assert after['ProcessId']==before['ProcessId']
        measured=sum(after[k]-before[k] for k in ('KernelModeTime','UserModeTime'))/1e7
        assert measured==resource['native_cpu_seconds'] and measured>=0 and after['PeakWorkingSetSize']*1024==resource['peak_working_set_bytes']
        assert resource['concurrent_model_servers_in_trial']==1 and resource['cpu_threads']==resource['prompt_threads']==2
        counts=Counter();times=[];model_paths=set()
        for link in history['raw']:
            row=read(checked(link));k=row['id'];q=qs[k];assert row['arm']=='025' and arm not in pred[k]
            assert history['started']<=row['started']<=row['ended']<=history['ended']
            times.append((datetime.fromisoformat(row['ended'])-datetime.fromisoformat(row['started'])).total_seconds()*1000)
            w=row['withdrawal'];guards[arm]+=int(w['denied'] and w['before']==w['after'])
            if not row.get('delivery'):
                assert row.get('error') and not row['observations'];pred[k][arm]=None;counts['missing']+=1;continue
            [d]=row['documents'];assert d['approved'] and d['scope']==k and d['text']==q['record'] and d==docs.setdefault(k,d)
            assert row['grant']['choice_options']==q['options'] and row['grant']['prompt_suffix']=='' and q['question'] in row['prompt']
            [event]=row['observations'];deliver=row['delivery'];receiver=row['receiver'];b=event['body'];r=event['response']
            assert digest(wire(b))==event['sha256']==receiver['sha256']==deliver['body_sha256'] and deliver['response']==r and b==receiver['body']
            assert k==receiver['task']==event['task'] and b['seed']==42 and b['temperature']==0 and b['grammar']=='root ::= [ABC]' and not b['cache_prompt']
            if arm==ARMS[0]:bodies[k]=b
            else:exact_inputs+=int(k in bodies and b==bodies[k])
            n=len(b['prompt']);output=r['tokens_predicted'];assert n==r['tokens_evaluated']==deliver['input_tokens'];budget_ok=budget_ok and n+2<=1024 and b['n_predict']==2 and 0<output<=2
            choice=r['content'].strip();assert choice in ('A','B','C')
            pred[k][arm]=None if r['truncated'] else choice;model_paths.add(Path(r['model']))
            counts.update(calls=1,input_tokens=n,output_tokens=output,native_prompt_ms=r['timings']['prompt_ms'],native_generation_ms=r['timings']['predicted_ms'])
        assert len(history['raw'])==len(times)==27 and len(model_paths)==1
        file=model_paths.pop()
        with file.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==plan['weights'][arm]
        assert resource['bytes']==file.stat().st_size
        cost[arm]=dict(counts,weight_bytes=resource['bytes'],cpu_seconds=measured,peak_working_set_bytes=resource['peak_working_set_bytes'],
            wall_ms_p50=float(np.quantile(times,.5)),wall_ms_p95=float(np.quantile(times,.95)),external_model_usd=0)
    assert len(pred)==27 and all(set(row)==set(ARMS) for row in pred.values())
    public=PANEL/'opened.json';release=BASE/'review/release.json'
    if not public.exists():
        _,key=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0);blob=checked(commit['sealed_gold']).read_bytes()
        plain=AESGCM(key).decrypt(blob[:12],blob[12:],AAD);assert digest(plain)==commit['plaintext_sha256']
        with public.open('xb') as f:f.write(plain)
    assert ref(public)['sha256']==commit['plaintext_sha256']
    if not release.exists():write(release,dict(sealed=sealed,commitment=plan['commitment'],opened_at=now(),answers=ref(public)))
    ev=read(release);assert ev['sealed']==sealed and ev['commitment']==plan['commitment'] and ev['answers']==ref(public) and end['sealed_at']<=ev['opened_at']
    answer={r['id']:r for r in read(public)['rows']};groups=defaultdict(list);cases=[];positions=Counter()
    for k,q in qs.items():
        actual=solve(q);letter='ABC'[q['options'].index(actual)];assert actual==answer[k]['answer'] and answer[k]['letter']==letter
        pair=[int(pred[k][a]==letter) for a in ARMS];groups[q['stratum']].append(pair);positions[q['stratum'],letter]+=1
        cases.append(dict(id=k,stratum=q['stratum'],expected=letter,observed=pred[k],correct=dict(zip(ARMS,pair))))
    assert len(positions)==9 and set(positions.values())=={3}
    rng=np.random.default_rng(9246);delta=np.zeros(10000);per={};total=Counter();gains=0
    for s,pairs in sorted(groups.items()):
        pairs=np.asarray(pairs);d=pairs[:,1]-pairs[:,0];delta+=rng.choice(d,size=(10000,9),replace=True).sum(axis=1)
        scores={a:int(x) for a,x in zip(ARMS,pairs.sum(axis=0))};per[s]=dict(scores=scores,gained=int(np.sum(d==1)),lost=int(np.sum(d==-1)))
        total.update(scores);gains+=int(np.sum(d)>0)
    ci=np.quantile(delta/27,[.025,.975],method='linear').tolist()
    superior=bool(ci[0]>0 and gains>=2 and all(p['scores'][ARMS[1]]>=p['scores'][ARMS[0]] for p in per.values())
                  and all(guards[a]==27 and not cost[a].get('missing') for a in ARMS) and exact_inputs==27 and budget_ok)
    return immutable(BASE/'review/independent-quality.json',dict(program=ref(Path(__file__).resolve()),candidate=plan['candidate'],weights=plan['weights'],
        method=plan['method'],registration=end['registration'],sealed=sealed,release=ref(release),commitment=plan['commitment'],
        by_stratum=per,totals=total,paired_delta=(total[ARMS[1]]-total[ARMS[0]])/27,paired_ci95=ci,superiority_supported=superior,
        identical_native_inputs=exact_inputs,budgets_met=budget_ok,withdrawals=guards,cost=cost,items=cases,
        scope='Matched local weights on 27 first-seen ordinary bounded decisions. Advisory comparison; no specialist or action acceptance inferred.'))


if __name__=='__main__':print(verify())
