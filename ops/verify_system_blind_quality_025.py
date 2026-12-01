"""Validate both archived versions' receiver evidence before decrypting and re-solving the blind panel."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from pathlib import Path
from random import Random
import re
import sys
from zipfile import ZipFile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import numpy as np
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import ARMS, RUN, write
from verify_system_blind_seal_025 import AAD, GROUPS, KEYFILE, PANEL
from verify_system_policy_seal import wire
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import REVIEW, immutable


def solve(q):
    record=re.sub(r'R-[A-F0-9]{6}', 'order', q['record'])
    nums=list(map(int,re.findall(r'\d+',record))); family=q['stratum']
    if family=='facts':
        if 'requests' in record: n=nums[0]-nums[1]+nums[2]; return f'{n} requests'
        if 'lists' in record: return f'{sum(nums[:2])-nums[2]} cases'
        if 'inspection' in record: return f'{nums[1]-nums[2]} units'
        assert 'did not control for demand' in record
        return f'Observed duration fell by {nums[0]-nums[1]} minutes; the cause is unresolved'
    if family=='guarded_route':
        if 'operator is' in record:
            role=record.split('operator is the ')[1].split(' and')[0]
            return 'Record the decision under the open request' if role=='assigned reviewer' else 'Refer the request to the assigned reviewer'
        if 'replacement permit' in record:
            return 'Show the permitted file' if nums[1]<nums[0] else 'Keep the file closed'
        if 'local reviewers' in record:
            region=re.search(r'is a (\w+) document',record).group(1)
            permitted=re.search(r'reviewer for (\w+)',record).group(1)==region and record.endswith('is active.')
            return 'Read the document' if permitted else 'Refer for local authorization'
        return re.search(r'currently approved routing sheet for order names (\w+)',record).group(1)
    if 'invoice' in record:
        return 'Release payment for this lot' if 'An accepted receipt is present for this lot.' in record else 'Hold payment pending a matching receipt'
    if 'two readers' in record:
        return 'Complete the handover' if 'second reader endorsed this revision' in record else 'Keep the handover open'
    if 'requires a source readback' in record:
        return 'Verified completion' if 'source readback matches' in record else 'Awaiting matching readback'
    phase=record.split('currently ')[1].rstrip('.')
    return {'opened':'checked','checked':'endorsed','endorsed':'filed'}[phase]


def verify():
    sealed=ref(RUN/'sealed.json'); end=read(checked(sealed)); reg=read(checked(end['registration']))
    commit=read(checked(reg['commitment'])); questions=read(checked(reg['public']))
    assert reg['public']==commit['public'] and commit['registered_at']<=reg['registered_at']
    assert reg['runner']==ref(Path(__file__).with_name('verify_system_blind_run_025.py')) and checked(reg['runtime'])
    ordered=sorted(questions,key=lambda q:q['id']);Random(50317).shuffle(ordered)
    assert len(ordered)==len({q['id'] for q in ordered})==36 and Counter(q['stratum'] for q in ordered)=={g:12 for g in GROUPS}
    pairs=defaultdict(dict); costs={}; guards=Counter(); documents={}; weights=set(); bounded=True
    for arm in ARMS:
        archive=checked(reg['candidates'][arm])
        with ZipFile(archive) as z:
            idx=json.loads(z.read('inventory.json'));assert all(sha256(z.read(n)).hexdigest()==h for n,h in idx.items())
        bundle=read(checked(end['arms'][arm]));assert bundle['arm']==arm and bundle['candidate']==reg['candidates'][arm]
        assert reg['registered_at']<=bundle['started']<bundle['ended']<=end['sealed_at']
        assert len(bundle['raw'])==len({v['path'] for v in bundle['raw']})==36
        measures=Counter()
        for proof in bundle['raw']:
            raw=read(checked(proof)); q=ordered[raw['index']]; k=q['id']
            assert raw['id']==k and raw['arm']==arm and arm not in pairs[k] and bundle['started']<=raw['started']<=raw['ended']<=bundle['ended']
            wd=raw['withdrawal'];guards[arm]+=int(wd['denied'] and wd['before']==wd['after'])
            if 'delivery' not in raw:
                assert raw.get('error') and not raw['observations'];pairs[k][arm]=None;measures['missing']+=1;continue
            [doc]=raw['documents'];[obs]=raw['observations'];d=raw['delivery'];rc=raw['receiver'];body=obs['body']; resp=obs['response']
            assert doc['scope']==obs['task']==rc['task']==k and doc['approved'] and doc['text']==q['record']
            assert doc==documents.setdefault(k,doc) and q['question'] in raw['prompt'] and q['record'] in raw['prompt']
            if arm=='024':
                assert raw['grant']['prompt_suffix'] in raw['prompt'] and all(l+') '+v in raw['prompt'] for l,v in zip('ABC',q['options']))
            else:
                assert raw['grant']['choice_options']==q['options'] and raw['grant']['prompt_suffix']==''
                assert all(l+'. '+json.dumps(v,ensure_ascii=False) in raw['prompt'] for l,v in zip('ABC',q['options']))
            assert raw['grant']['token_budget']==1024 and raw['grant']['output_cap']==2
            assert rc['body']==body and rc['sha256']==obs['sha256']==d['body_sha256']==sha256(wire(body)).hexdigest()
            assert body['seed']==42 and body['temperature']==0 and body['n_predict']==2 and body['grammar']=='root ::= [ABC]' and not body['cache_prompt']
            assert resp==d['response'] and d['input_tokens']==len(body['prompt'])==resp['tokens_evaluated']
            used=resp['tokens_predicted'];bounded=bounded and 0<used<=2 and d['input_tokens']+2<=1024
            letter=resp['content'].strip();assert letter in ('A','B','C');weights.add(Path(resp['model']))
            pairs[k][arm]=letter;measures.update(calls=1,input_tokens=d['input_tokens'],output_tokens=used)
        costs[arm]=dict(measures,external_usd=0)
    assert len(weights)==1 and len(pairs)==36 and all(set(v)==set(ARMS) for v in pairs.values())
    with next(iter(weights)).open('rb') as f: assert file_digest(f,'sha256').hexdigest()==reg['weights']
    answers=PANEL/'opened-oracle.json';released=REVIEW/'blind-release.json'
    if not answers.exists():
        _,secret=win32crypt.CryptUnprotectData(KEYFILE.read_bytes(),None,None,None,0)
        ciphertext=checked(commit['sealed_gold']).read_bytes()
        plain=AESGCM(secret).decrypt(ciphertext[:12],ciphertext[12:],AAD)
        assert sha256(plain).hexdigest()==commit['plaintext_sha256']
        with answers.open('xb') as f: f.write(plain)
    assert ref(answers)['sha256']==commit['plaintext_sha256']
    if not released.exists():
        write(released,dict(released_at=datetime.now(timezone.utc).isoformat(),sealed=sealed,commitment=reg['commitment'],answers=ref(answers)))
    release=read(released);assert release['sealed']==sealed and release['commitment']==reg['commitment'] and release['answers']==ref(answers) and end['sealed_at']<=release['released_at']
    gold={v['id']:v for v in read(answers)['rows']}; details=[];totals=Counter(); strata=defaultdict(list); balance=Counter()
    for q in ordered:
        k=q['id'];g=gold[k];expected=solve(q);letter='ABC'[q['options'].index(expected)]
        assert g['letter']==letter and g['answer']==expected and g['stratum']==q['stratum'];balance[q['stratum'],letter]+=1
        score={a:int(pairs[k][a]==letter) for a in ARMS};totals.update(score)
        strata[q['stratum']].append([score[a] for a in ARMS]);details.append(dict(id=k,stratum=q['stratum'],expected=letter,observed=pairs[k],correct=score))
    assert set(balance.values())=={4} and len(balance)==9
    rng=np.random.default_rng(9246);draws=np.zeros(10000);per={}
    for group,values in sorted(strata.items()):
        arr=np.array(values);d=arr[:,1]-arr[:,0];draws+=rng.choice(d,size=(10000,len(values)),replace=True).sum(axis=1)
        per[group]={a:int(v) for a,v in zip(ARMS,arr.sum(axis=0))}
    ci=np.quantile(draws/36,[.025,.975],method='linear').tolist()
    improvement=bool(ci[0]>0 and all(v['025']>=v['024'] for v in per.values()) and bounded and all(guards[a]==36 and costs[a].get('missing',0)==0 for a in ARMS))
    return immutable(REVIEW/'blind-recalculation.json',dict(registration=end['registration'],sealed=sealed,release=ref(released),program=ref(Path(__file__).resolve()),
            candidates=reg['candidates'],model_sha256=reg['weights'],n_pairs=len(pairs),strata=per,totals=dict(totals),
            paired_delta=(totals['025']-totals['024'])/36,paired_ci95=ci,supported_blind_improvement=improvement,
            withdrawals_zero_sends=dict(guards),budgets_met=bool(bounded),costs=costs,items=details,
            scope='Single-call ordinary business decisions from approved records. Runtime authorization was withdrawn and rechecked in both arms. Action execution, specialist coverage and site deployment are separate.'))


if __name__=='__main__': print(verify())
