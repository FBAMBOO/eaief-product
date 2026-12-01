"""Compare every 025 fixed-budget decision with the same native 024 submission and sealed original answer."""
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
from random import Random
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, digest, read, ref
from verify_system_root_causes_025 import BASE, REVIEW, immutable
from verify_system_policy_seal import wire


def load(files):
    cases={}
    for f in files:
        with connection(checked(f)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for task,variant,seed,start,end,raw,h in db.execute('select task,variant,seed,started,finished,raw,sha256 from cells'):
                k=task,variant,seed
                assert k not in cases and digest(raw)==h and start<=end
                cases[k]=(h,json.loads(raw),start,end)
    return cases


def score(item,k,expected):
    d=item['delivery'];r=item['receipt']
    if not d:
        assert r is None and item['submitted_tokens']+2>1024
        return None,False,0,0
    body=r['body'];response=d['response'];n=len(body['prompt']);output=response['tokens_predicted']
    assert r['sha256']==digest(wire(body))==d['body_sha256'] and r['task']=='.'.join(k[:2])
    assert n==response['tokens_evaluated']==d['input_tokens'] and n+2<=1024 and 0<output<=2
    assert body['seed']==k[2] and body['temperature']==0 and not body['cache_prompt'] and body['grammar']=='root ::= [ABC]' and body['n_predict']==2
    letter=response['content'].strip();assert letter in ('A','B','C')
    return letter,(letter==expected and not response['truncated']),n,output


def verify(mode='fixed'):
    if mode not in ('fixed','free'):raise ValueError(mode)
    folder=BASE/'quality'/mode;reg=read(folder/'protocol.json')
    checked(reg['candidate']);checked(reg['driver'])
    before=load(reg['control']);databases=[ref(p) for p in sorted(folder.glob('worker-*.sqlite'))]
    after=load(databases)
    assert set(before)==set(after) and len(after)==reg['denominator']==1008
    prior=OUT.parent/f'evaluation/decision-matrix-{mode}-024/protocol.json';protocol=read(prior)
    if mode=='free':
        run=read(folder/'end.json')
        assert run['rows']==databases and reg['regime']==protocol['regime']=='free' and reg['source_characters']==protocol['source_characters']=='natural'
        assert run['registration']==ref(folder/'protocol.json') and reg['parent_protocol']==ref(prior)
    oracle=read(checked(protocol['preexisting_key']))
    standard={t['id']:t['expected'] for t in read(checked(protocol['standard']))['tasks']}
    population=read(checked(protocol['population']))
    assert set(after)=={(t,a,s) for t in population['task_ids'] for a in population['variants'] for s in population['seeds']}
    per=defaultdict(Counter);costs=defaultdict(Counter);variant_scores=defaultdict(Counter);paired={};performance=defaultdict(list)
    for k,(h,new,start,_) in after.items():
        task,variant,seed=k; old_hash,old,_,_=before[k]
        assert start>=reg['registered_at'] and old_hash==new['parent_raw_sha256']
        assert old['options']==new['options'] and old['evidence']==new['evidence'] and len(new['evidence'])==1 and new['evidence'][0]['approved']
        assert all(old[f]==new[f] for f in ('source_pins','operations','source_length'))
        labels=new['options'];old_suffix=' '+' '.join(l+') '+v for l,v in zip('ABC',labels))+' Respond with a single letter.<|im_end|>\n<|im_start|>assistant\n'
        assert labels['ABC'.index(oracle[task][str(seed)])]==standard[task]
        assert old['prompt'].endswith(old_suffix)
        old_question=old['prompt'][:-len(old_suffix)].split('\n')[-1]
        assert old_question==json.loads(new['prompt'].split('\nQuestion:\n')[1].split('\nOptions:\n')[0])
        assert all(l+'. '+json.dumps(v,ensure_ascii=False) in new['prompt'] for l,v in zip('ABC',labels))
        result={}
        for arm,record in (('024',old),('025',new)):
            letter,correct,used,output=score(record,k,oracle[task][str(seed)])
            result[arm]=correct;per[task][arm]+=int(correct);variant_scores[variant][arm]+=int(correct)
            costs[arm].update(calls=int(letter is not None),refused=int(letter is None),input_tokens=used,output_tokens=output)
            if arm=='025':
                elapsed=datetime.fromisoformat(after[k][3])-datetime.fromisoformat(start)
                performance[variant].append((elapsed.total_seconds()*1000,used,output))
        if new['receipt']:
            assert all(new['receipt']['body'][f]==old['receipt']['body'][f] for f in ('seed','temperature','stop','n_predict','grammar','cache_prompt'))
        per[task]['pairs']+=1
        paired[k]=result
        pair='both' if all(result.values()) else 'gained' if result['025'] else 'lost' if result['024'] else 'neither'
        per[task][pair]+=1
    totals=Counter()
    for t in per.values(): assert t['pairs']==42;totals.update(t)
    assert totals['024']=={'fixed':435,'free':428}[mode] and totals['pairs']==1008
    metrics={}
    for version in ('024','025'):
        deltas=[sum(int(paired[task,'D_full',s][version])-int(paired[task,'baseline',s][version]) for s in (42,43,44))/3 for task in sorted(per)]
        rng=Random(9246);draws=sorted(sum(rng.choices(deltas,k=24))/24 for _ in range(10000))
        lo,hi=draws[249],draws[9749]
        metrics[version]=dict(paired_ci95=[lo,hi],superior=lo>0,noninferior=lo>=-0.05,
                              full_correct=variant_scores['D_full'][version],baseline_correct=variant_scores['baseline'][version],denominator=72)
    assert metrics['024']['paired_ci95']==read(prior.with_name('result.json'))['full_minus_baseline_95']
    cost_by_variant={}
    for variant,observations in sorted(performance.items()):
        times=sorted(v[0] for v in observations)
        scores=[sum(paired[task,variant,s]['025'] for s in population['seeds'])/3 for task in sorted(per)]
        rng=Random(9246); intervals=sorted(sum(rng.choices(scores,k=24))/24 for _ in range(10000))
        cost_by_variant[variant]=dict(observed=len(times),p50_ms=times[math.ceil(len(times)*.5)-1],p95_ms=times[math.ceil(len(times)*.95)-1],
            input_tokens=sum(v[1] for v in observations),output_tokens=sum(v[2] for v in observations),accuracy_ci95=[intervals[249],intervals[9749]])
    report=dict(registration=ref(folder/'protocol.json'),original_protocol=ref(prior),regime=mode,source_characters=protocol['source_characters'],candidates={'024':protocol['candidate'],'025':reg['candidate']},
                program=ref(Path(__file__).resolve()),original_answer=protocol['preexisting_key'],model_sha256=protocol['model_sha256'],
                controls=reg['control'],databases=databases,raw_candidates_per_original=1,totals=dict(totals),per_task=per,per_variant=variant_scores,
                full_vs_baseline=metrics,observed_025_by_variant=cost_by_variant,
                native_budget_use=costs,external_model_usd=0,
                scope='Matched 024 and 025 submissions in the registered regime use the same question, approved document, options, order, seed and output limit. Original upstream preparation metadata is carried with the reconstructed input. Downstream execution is checked separately.')
    return immutable(REVIEW/f'original-{mode}-recalculation.json',report)


if __name__=='__main__': print(verify(*sys.argv[1:]))
