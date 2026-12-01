"""Score the previously sealed, paired position-control experiment from delivered native responses."""
from collections import Counter,defaultdict
from datetime import datetime,timezone
from hashlib import sha256
import os
from pathlib import Path
import sys
import numpy as np
import win32crypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,ref,read,save
from verify_system_position_seal import FOLDER,AAD,wire,write


def verify():
    base=FOLDER.parent/'position-comparison-024'
    end=ref(base/'sealed-predictions.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    commitment=p['commitment'];c=read(checked(commitment));protocol=read(checked(p['method']))
    assert e['exit']==[0,0] and e['candidate']==p['candidate']==protocol['candidate'] and c['panel']==p['public']
    assert max(c['registered_at'],protocol['registered_at'])<=p['registered_at']<=e['started_at']
    questions={v['id']:v for v in read(checked(p['public']))};votes={};guards=set();cost=defaultdict(Counter);choices=defaultdict(Counter)
    assert len(e['raw'])==len({v['path'] for v in e['raw']})==72
    for pin in e['raw']:
        row=read(checked(pin));key=row['id'];q=questions[key]
        if 'refused' in row:
            assert row['refused'] and row['before']==row['after'] and row['before']>=6 and key not in guards
            guards.add(key);continue
        arm=row['arm'];assert arm in {'unchanged','rotation'} and (key,arm) not in votes and row['stratum']==q['stratum']
        calls=row['calls'];assert [x['seed'] for x in calls]==[42,43,44]
        selection=[];spent=0
        for i,x in enumerate(calls):
            shift=0 if arm=='unchanged' else i;opts=q['options'][shift:]+q['options'][:shift]
            assert x['shift']==shift and x['options']==opts and all('ABC'[j]+') '+v in x['prompt'] for j,v in enumerate(opts))
            assert e['started_at']<=x['started_at']<=x['ended_at']<=e['ended_at'] and q['question'] in x['prompt']
            [source]=x['documents'];assert source['text']==q['record'] and source['approved'] and source['scope']==key
            [r]=x['received'];body=r['body'];response=r['response']
            assert r['task']==key and r['sha256']==x['receiver']['sha256']==x['delivery']['body_sha256']==sha256(wire(body)).hexdigest()
            assert body==x['receiver']['body'] and response==x['delivery']['response'] and body['seed']==x['seed'] and body['temperature']==0 and body['n_predict']==2
            input_n=len(body['prompt']);output_n=response['tokens_predicted'];assert input_n==x['input_tokens']==response['tokens_evaluated'] and 0<output_n<=2
            letter=response['content'].strip();assert letter in ('A','B','C')
            selection.append(opts['ABC'.index(letter)]);choices[arm][letter]+=1;spent+=input_n+2;cost[arm].update(calls=1,input_tokens=input_n,output_tokens=output_n)
        assert spent<=1024
        mode,n=Counter(selection).most_common(1)[0];votes[key,arm]=mode if n>=2 else None
    assert len(votes)==48 and len(guards)==24 and set(questions)==guards
    dst=FOLDER/'answers.json';released=FOLDER/'released.json'
    if not dst.exists():
        keyfile=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/position-holdout-024.dpapi'
        _,secret=win32crypt.CryptUnprotectData(keyfile.read_bytes(),None,None,None,0)
        ciphertext=checked(c['oracle_ciphertext']).read_bytes()
        plaintext=AESGCM(secret).decrypt(ciphertext[:12],ciphertext[12:],AAD)
        assert sha256(plaintext).hexdigest()==c['oracle_plaintext_sha256'];write(dst,plaintext)
    assert ref(dst)['sha256']==c['oracle_plaintext_sha256']
    if not released.exists():
        write(released,wire(dict(released_at=datetime.now(timezone.utc).isoformat(),answers=ref(dst),commitment=commitment,predictions=end,controller=ref(Path(__file__).resolve()))))
    assert read(released)['predictions']==end and e['ended_at']<=read(released)['released_at']
    entries=[];strata=defaultdict(list);counts=defaultdict(Counter)
    for g in read(dst)['rows']:
        key=g['id'];q=questions[key];assert g['answer']==q['options']['ABC'.index(g['letter'])] and q['stratum']==g['stratum']
        scores={arm:int(votes[key,arm]==g['answer']) for arm in ('unchanged','rotation')}
        for arm,val in scores.items():counts[g['stratum']].update({arm:val});counts['all'].update({arm:val})
        delta=scores['rotation']-scores['unchanged'];strata[g['stratum']].append(delta)
        entries.append(dict(id=key,stratum=g['stratum'],gold=g['answer'],actual={arm:votes[key,arm] for arm in scores},scores=scores))
    assert len({x['id'] for x in entries})==24 and sorted(map(len,strata.values()))==[6]*4
    rng=np.random.default_rng(9246)
    means=sum(rng.choice(strata[s],size=(10000,6),replace=True).sum(axis=1) for s in sorted(strata))/24
    ci=np.quantile(means,[.025,.975]).tolist()
    return save('position-quality-024',dict(candidate=p['candidate'],registration=reg,protocol=p['method'],sealed=end,answers=ref(dst),released=ref(released),recalculator=ref(Path(__file__).resolve()),scores=counts,cost=cost,rendered_letters=choices,paired_ci=ci,improvement_supported=bool(ci[0]>0 and all(sum(a)>=0 for a in strata.values())),no_decision={arm:sum(v is None for (key,a),v in votes.items() if a==arm) for arm in choices},blocked_without_delivery=len(guards),items=entries))
if __name__=='__main__':print(verify())
