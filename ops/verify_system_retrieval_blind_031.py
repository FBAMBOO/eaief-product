"""Directly audit blind native deliveries, open the committed answers, and compute paired trial metrics."""
from collections import Counter,defaultdict
from hashlib import file_digest
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_gate_031 import ARM,MODES,MODEL,native_tokens,inspect_prompt,interval
from verify_system_retrieval_seal_031 import BASE,PANEL,KEY,AAD
from verify_system_policy_seal import now,wire
from verify_system_reuse import checked,read,ref,digest
from verify_system_root_causes_025 import immutable


def solve(question,record,opts):
    case=re.search(r'R-[A-F0-9]{6}',question)[0]
    combined=question+'\n'+record
    if 'Each inspection' in question:
        cap=int(re.search(r'limit of (\d+)',question)[1])
        match=re.search('Inspections already used for '+case+r': (\d+)\.',combined)
        prefix='Request' if not match else 'Schedule' if int(match[1])<cap else 'Close'
    elif 'eligibility rule' in question:
        match=re.search('Current entry for '+case+r': (supervised client work|classroom study);',combined)
        prefix='Request' if not match else 'Post to the eligible' if match[1]=='supervised client work' else 'Post to the excluded'
    else:
        match=re.search('Revision '+case+r': impact review completed; release signature (verified|absent)\.',combined)
        prefix='Request' if not match else 'Publish' if match[1]=='verified' else 'Hold'
    [answer]=[o for o in opts if o.startswith(prefix)]
    return answer


def reopen_gold(panel,key,aad,reg,seal):
    commit=read(checked(reg['commitment']))
    opened=panel/'opened.json'
    if not opened.exists():
        _,secret=win32crypt.CryptUnprotectData(key.read_bytes(),None,None,None,0)
        cipher=checked(commit['sealed_gold']).read_bytes();plain=AESGCM(secret).decrypt(cipher[:12],cipher[12:],aad)
        assert digest(plain)==commit['plaintext_sha256']
        with opened.open('xb') as f:f.write(plain)
    assert ref(opened)['sha256']==commit['plaintext_sha256']
    release=panel/'release.json'
    event=immutable(release,dict(opened_at=read(release)['opened_at'] if release.exists() else now(),
                                 after=seal,commitment=reg['commitment'],opened=ref(opened)))
    assert read(checked(seal))['sealed_at']<=read(checked(event))['opened_at']
    return {r['id']:r for r in read(opened)['items']},event


def audit_raw(run,version,reg,end,questions,expected_count=216):
    bundle=read(checked(end['versions'][version]))
    assert bundle['candidate']==reg['candidates'][version] and bundle['registration']==end['registration']
    assert reg['registered_at']<=bundle['started']<=bundle['ended']<=end['sealed_at']
    observations={};costs=Counter();weights=set()
    for file in bundle['raw']:
        with closing(sqlite3.connect(checked(file).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for ident,mode,arm,seed,began,finished,raw,h in db.execute('select * from cells'):
                assert digest(raw)==h and bundle['started']<=began<=finished<=bundle['ended']
                r=json.loads(raw);q=questions[ident];key=ident,mode,arm,seed
                assert (r['id'],r['mode'],r['arm'],r['seed'])==key and key not in observations
                assert r['options']==q['orders'][seed-42] and arm in ARM and mode in MODES
                [doc]=r['documents'];text=q['record'][:640] if mode=='fixed' else q['record']
                source=text if arm=='D_full' else 'No retrieved records.'
                assert doc['scope']==ident and doc['approved'] and doc['text']==source and doc['source_sha256']==doc['evidence_ref']['id']
                assert r['statements']==([f"SELECT body FROM records WHERE id='{ident}'"] if arm=='D_full' else [])
                inspect_prompt(version,r['prompt'],doc,q['question'],r['options'])
                wd=r['withdrawal'];assert wd['denied'] and wd['before']==wd['after']
                tokens=native_tokens(r['prompt']);assert len(tokens)==r['submitted_tokens']
                delivery=r['delivery'];choice=None
                if delivery:
                    receipt=r['receipt'];body=receipt['body'];answer=delivery['response']
                    assert receipt['task']==ident and body['prompt']==tokens and body['n_predict']==2 and body['seed']==seed
                    assert body['temperature']==0 and body['grammar']=='root ::= [ABC]' and body['stop']==['\n'] and not body['cache_prompt']
                    assert receipt['sha256']==delivery['body_sha256']==digest(wire(body))
                    assert len(tokens)==answer['tokens_evaluated']==delivery['input_tokens'] and len(tokens)+2<=1024
                    assert 0<answer['tokens_predicted']<=2 and Path(answer['model']).samefile(MODEL)
                    weights.add(Path(answer['model']));costs.update(sent=1,input_tokens=len(tokens),output_tokens=answer['tokens_predicted'])
                    letter=answer['content'].strip();assert letter in ('A','B','C')
                    if not answer['truncated']:choice=r['options']['ABC'.index(letter)]
                else:
                    assert r['receipt'] is None and len(tokens)+2>1024;costs['refused']+=1
                observations[key]=dict(choice=choice,raw=h,source_sha256=digest(source.encode()),after_withdrawal=0)
    assert len(observations)==expected_count and len(weights)==1
    return observations,costs


def summarize(versions,questions,gold,observations):
    segments={};comparisons={};details=[]
    for mode in MODES:
        by_family=defaultdict(lambda:defaultdict(list));tallies=defaultdict(Counter);orders=Counter()
        for ident,q in sorted(questions.items()):
            g=gold[ident];family=g['pair'];condition=g['condition']
            source=q['record'][:640] if mode=='fixed' else q['record']
            target=solve(q['question'],source,q['orders'][0]);without=solve(q['question'],'',q['orders'][0])
            assert (target,without)==(g['target'],g['no_source_supported'])
            for version in versions:
                for arm in ARM:
                    answers=[]
                    for seed in (42,43,44):
                        obs=observations[version][ident,mode,arm,seed];choice=obs['choice'];answer=int(choice==target)
                        s=tallies[version+'/'+arm];s.update(n=1,frozen_correct=answer,supported=int(choice==(target if arm=='D_full' else without)))
                        s[condition+'_correct']+=answer;answers.append(choice)
                        by_family[family][version+'/'+arm].append(answer)
                        details.append(dict(id=ident,pair=family,domain=g['domain'],condition=condition,mode=mode,version=version,
                           arm=arm,seed=seed,actual=choice,target=target,evidence_supported=(choice==(target if arm=='D_full' else without)),raw=obs['raw']))
                    orders[version+'/'+arm]+=int(len(set(answers))==1 and answers[0] is not None)
        trials={}
        for name,left,right in [(v+'_retrieval',v+'/D_full',v+'/baseline') for v in versions]+[('full_vs_prior',versions[-1]+'/D_full',versions[0]+'/D_full')]:
            diffs=[(sum(v[left])-sum(v[right]))/len(v[left]) for _,v in sorted(by_family.items())]
            ci=interval(diffs);pairs=Counter()
            for data in by_family.values():
                for x,y in zip(data[left],data[right]):
                    pairs['both' if x and y else 'gained' if x else 'lost' if y else 'neither']+=1
            trials[name]=dict(delta=sum(diffs)/len(diffs),ci95=ci,noninferior=ci[0]>=-.05,paired=pairs)
        for v in versions:
            tests=0;reversed_correct=0
            for family in by_family:
                ids=[i for i,g in gold.items() if g['pair']==family and g['condition']=='decisive']
                if not ids:continue
                assert len(ids)==2 and len({gold[k]['target'] for k in ids})==2
                for seed in (42,43,44):
                    tests+=1;reversed_correct+=all(observations[v][k,mode,'D_full',seed]['choice']==gold[k]['target'] for k in ids)
            trials[v+'_decisive_reversal']=dict(paired_orders=tests,both_states_correct=reversed_correct)
        segments[mode]=dict(tallies);comparisons[mode]=dict(contrasts=trials,all_three_orders_same_answer=orders)
    return segments,comparisons,details


def verify():
    run=BASE/'blind-native-retry';seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    commit=read(checked(reg['commitment']));assert commit['registered_at']<=reg['registered_at'] and reg['public']==commit['public']
    assert checked(reg['runner']).parent==run and checked(read(run/'recovery.json')['original_registration']).is_file()
    questions={q['id']:q for q in read(checked(reg['public']))};assert len(questions)==18
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={k:v['record'] for k,v in questions.items()}
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    versions=('030','031');data={};costs={}
    for v in versions:data[v],costs[v]=audit_raw(run,v,reg,end,questions)
    gold,released=reopen_gold(PANEL,KEY,AAD,reg,seal)
    assert set(questions)==set(gold)
    results,comparisons,details=summarize(versions,questions,gold,data)
    return immutable(BASE/'review/blind-retrieval.json',dict(program=ref(Path(__file__).resolve()),candidates=reg['candidates'],
        registration=end['registration'],recovery=ref(run/'recovery.json'),sealed=seal,commitment=reg['commitment'],
        released=released,results=results,comparisons=comparisons,costs=costs,items=details,weights=reg['weights']))


if __name__=='__main__':print(verify())
