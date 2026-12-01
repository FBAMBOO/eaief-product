"""Validate both 024 native model executions before opening their independently committed gold file."""
from collections import Counter,defaultdict
from datetime import datetime,timezone
from hashlib import file_digest,sha256
import json,os,sys
from pathlib import Path
from random import Random
import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref,save
from verify_system_weight_seal import FOLDER,AAD,wire,write
from verify_system_weight_statistics import summarize

ARMS={'Qwen2.5-0.5B':'small','Qwen2.5-1.5B':'large'}


def reveal(commit,seal):
    dst=FOLDER/'answers.json';receipt=FOLDER/'released.json';c=read(checked(commit))
    if not dst.exists():
        keyfile=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/weight-holdout-024.dpapi'
        _,key=win32crypt.CryptUnprotectData(keyfile.read_bytes(),None,None,None,0)
        packed=checked(c['oracle_ciphertext']).read_bytes();plain=AESGCM(key).decrypt(packed[:12],packed[12:],AAD)
        assert sha256(plain).hexdigest()==c['oracle_plaintext_sha256']
        write(dst,plain)
    assert ref(dst)['sha256']==c['oracle_plaintext_sha256']
    if not receipt.exists():
        write(receipt,wire(dict(answers=ref(dst),sealed=seal,commitment=commit,released_at=datetime.now(timezone.utc).isoformat(),recalculator=ref(Path(__file__).resolve()))))
    r=read(receipt);assert r['sealed']==seal and r['answers']==ref(dst) and read(checked(seal))['ended_at']<=r['released_at']
    return dst,ref(receipt)


def verify():
    folder=FOLDER.parent/'weight-comparison-024';sealed=ref(folder/'sealed-predictions.json');e=read(checked(sealed));p=read(checked(e['registration']));c=read(checked(p['commitment']));method=read(checked(p['method']))
    assert e['exit']==0 and p['candidate']==e['candidate']==method['candidate']==read(OUT/'installed-reference-024.json')['candidate']
    assert p['driver']==method['driver'] and c['panel']==p['public'] and set(p['weights'])==set(ARMS) and len(set(p['weights'].values()))==2
    assert max(c['registered_at'],method['registered_at'])<=p['registered_at']<=e['started_at']<e['ended_at']
    assert len(e['raw'])==len({f['path'] for f in e['raw']})==72
    raw={Path(f['path']).name:read(checked(f)) for f in e['raw']};questions=read(checked(c['panel']))
    stock=sorted(questions,key=lambda q:q['id']);Random(50317).shuffle(stock)
    assert len(stock)==len({q['id'] for q in stock})==24 and all(n==6 for n in Counter(q['stratum'] for q in stock).values())
    outcomes={};times=defaultdict(list);models={};cost=defaultdict(Counter);guarded=0;budgets=True;identical_tokens=0
    first=Counter();letters=defaultdict(Counter)
    for i,q in enumerate(stock):
        both={name:raw[f'{i}-{name}.json'] for name in ARMS};withdrawal=raw[f'{i}-withdrawal.json']
        assert withdrawal['id']==q['id'] and set(withdrawal['checks'])==set(ARMS)
        ordered=sorted(both,key=lambda a:both[a]['started_at'])
        assert ordered==list(ARMS)[::1 if i%2==0 else -1] and both[ordered[0]]['ended_at']<=both[ordered[1]]['started_at']
        first[ARMS[ordered[0]]]+=1
        for name,row in both.items():
            arm=ARMS[name];assert row['id']==q['id'] and row['stratum']==q['stratum'] and row['order']==i and row['arm']==name
            assert e['started_at']<=row['started_at']<=row['ended_at']<=e['ended_at']
            duration=(datetime.fromisoformat(row['ended_at'])-datetime.fromisoformat(row['started_at'])).total_seconds()
            assert duration>=0;times[arm].append(duration)
            denial=withdrawal['checks'][name];guarded+=int(denial['refused'] and denial['before']==denial['after'])
            if not row['received']:
                assert row.get('budget_refused') or row.get('error')
                outcomes[q['id'],arm]=None;cost[arm]['refusals']+=1;continue
            [r]=row['received'];body=r['body'];response=r['response'];[doc]=row['documents']
            assert doc['approved'] and doc['scope']==q['id'] and doc['text']==q['record'] and r['task']==row['receiver']['task']==q['id']
            assert q['question'] in row['prompt'] and all(letter+') '+v in row['prompt'] for letter,v in zip('ABC',q['options']))
            assert r['sha256']==sha256(wire(body)).hexdigest()==row['receiver']['sha256']==row['delivery']['body_sha256'] and body==row['receiver']['body']
            assert row['delivery']['response']==response and body['seed']==42 and body['grammar']=='root ::= [ABC]' and body['n_predict']==2 and body['temperature']==0 and not body['cache_prompt']
            intok=len(body['prompt']);outtok=response['tokens_predicted'];assert intok==row['input_tokens']==row['delivery']['input_tokens']==response['tokens_evaluated'] and 0<outtok<=2
            budgets=budgets and intok+2<=1024
            model=Path(response['model']);assert models.setdefault(name,model)==model
            letter=response['content'].strip();assert letter in ('A','B','C');outcomes[q['id'],arm]=letter;letters[arm][letter]+=1
            cost[arm].update(calls=1,input_tokens=intok,output_tokens=outtok)
        left,right=list(both.values())
        if left['received'] and right['received']:
            assert left['prompt']==right['prompt'] and left['documents']==right['documents']
            identical_tokens+=int(left['received'][0]['body']['prompt']==right['received'][0]['body']['prompt'])
    assert len(outcomes)==48 and set(first.values())=={12}
    specs=read(checked(p['new_weight_registration']));assert specs['assets']['weights']==p['weights']['Qwen2.5-1.5B']
    assert all(f['path'] and checked(f) for f in (p['runtime'],specs['source'],p['driver']))
    for name,path in models.items():
        with path.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==p['weights'][name]
        cost[ARMS[name]].update(weight_bytes=path.stat().st_size)
    dst,release=reveal(p['commitment'],sealed);gold={r['id']:r for r in read(dst)['rows']}
    result=summarize(questions,gold,outcomes)
    for arm,m in cost.items():
        m['external_model_cost_usd']=0;m['wall_seconds_total']=sum(times[arm]);m['case_seconds_p50']=float(np.quantile(times[arm],.5));m['case_seconds_p95']=float(np.quantile(times[arm],.95))
    nonmissing=all(v is not None for v in outcomes.values())
    supported=bool(nonmissing and guarded==48 and budgets and result['per_stratum_no_worse'] and result['strict_positive_lower'])
    return save('weight-quality-024',dict(candidate=p['candidate'],registration=e['registration'],method=p['method'],execution=sealed,commitment=p['commitment'],independent_reveal=release,weights=p['weights'],new_supply=p['new_weight_registration'],cost=cost,rendered_letters=letters,first_by_arm=first,pairs_identical_tokenized_prompt=identical_tokens,withdrawal_refusals_zero_sends=guarded,budgets_met=budgets,complete_pairs=nonmissing,large_advantage_supported=supported,scores=result,recalculator=ref(Path(__file__).resolve()),statistician=ref(Path(__file__).with_name('verify_system_weight_statistics.py')),scope='Single-call comparison on the separate blinded 24-item ordinary business panel. Production weights and official 1008-key benchmark retain their own identities and scores.'))
if __name__=='__main__':print(verify())
