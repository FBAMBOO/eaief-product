"""Score matched full and no-retrieval native deliveries with one licensed alternative weight."""
from collections import Counter
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_original_quality_025 import load,score
from verify_system_retrieval_gate_031 import ARM,SEEDS,MODES,interval
from verify_system_retrieval_gate_033 import inspect
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033/model-1p5'
SUPPLY=OUT.parent/'evaluation/model-supply-1p5-001/receipt.json'
TRIAL=OUT.parent/'evaluation/weight-comparison-024/trial-weight-registration.json'
WEIGHT=Path(read(SUPPLY)['cached']).resolve()
HASH='6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'


@lru_cache(maxsize=512)
def tokenize(prompt):
    return json.loads(subprocess.run([TOKENIZER,'-m',WEIGHT,'--stdin','--ids','--no-bos'],input=prompt.encode(),capture_output=True,check=True).stdout)


def verify():
    path=BASE/'gate/end.json';end=read(path);plan=read(checked(end['registration']));reference=OUT.parent/'remediation-033'
    validated=ref(reference/'review/overall-gate.json');previous=read(checked(read(checked(validated))['sealed']))
    assert plan['candidate']==end['candidate']==previous['candidate'] and plan['research_model_sha256']==HASH
    with WEIGHT.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==HASH==read(SUPPLY)['expected_sha256']
    assert plan['weight_supply']==ref(SUPPLY) and plan['descriptor']==ref(TRIAL) and read(TRIAL)['assets']['weights']==HASH
    assert plan['registered_license']==read(SUPPLY)['license']=='Apache-2.0' and plan['external_usd_limit']==0
    measured=ref(BASE/'measured-run.json');raw_cost=read(checked(measured))
    assert raw_cost['native']==ref(path) and raw_cost['registration']==end['registration']
    cost_rows=[]
    for cost in raw_cost['resources']:
        r=read(checked(cost));before,after=r['before'],r['after']
        assert r['model']==HASH and r['bytes']==WEIGHT.stat().st_size and before['ProcessId']==after['ProcessId']
        assert r['cpu_seconds']==sum(after[k]-before[k] for k in ('KernelModeTime','UserModeTime'))/1e7 and r['cpu_seconds']>=0
        assert r['peak_working_set_bytes']==after['PeakWorkingSetSize']*1024>0
        cost_rows.append(r)
    assert {(r['mode'],r['worker']) for r in cost_rows}=={(m,i) for m in MODES for i in range(3)}
    old_plan=read(checked(previous['registration']));assert old_plan['sources']==plan['sources'] and plan['seeds']==list(SEEDS) and set(plan['arms'])==set(ARM)
    rules={};metadata=read(checked(plan['public_metadata']))
    for mode in MODES:
        params=read(checked(plan['sources'][mode]['parent']));tasks=sorted(read(checked(params['population']))['task_ids'])
        assert params['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        assert '10000 bootstrap repetitions seeded 9246' in params['rule'] and 'at least -0.05' in params['rule']
        previous_rows=load(previous['regimes'][mode]['rows']);current=load(end['regimes'][mode]['rows'])
        assert set(current)==set(previous_rows)=={(t,a,s) for t in tasks for a in ARM for s in SEEDS}
        assert [i['sha256'] for i in end['regimes'][mode]['sources']]==[i['sha256'] for i in previous['regimes'][mode]['sources']]
        keys=read(checked(params['preexisting_key']));official={t['id']:t['expected'] for t in read(checked(params['standard']))['tasks']}
        counts=Counter();arm_scores=Counter();points={};items=[]
        for key,(h,r,start,finish) in sorted(current.items()):
            task,arm,seed=key;ph,p,_,_=previous_rows[key]
            for name in ('evidence','options','source_pins','operations','source_length','prompt','parent_raw_sha256'):
                assert r[name]==p[name],(key,name)
            assert plan['registered_at']<=start<=finish<=end['finished']
            inspect('033',r['prompt'],r['evidence'][0],metadata[task]['prompt']+' Choose the outcome consistent with this request and the scoped records.',r['options'])
            target=keys[task][str(seed)];assert r['options']['ABC'.index(target)]==official[task]
            letter,correct,n,k=score(r,key,target);token_ids=tokenize(r['prompt'])
            assert len(token_ids)==r['submitted_tokens']
            if r['receipt']:
                body=r['receipt']['body'];response=r['delivery']['response'];basis=p['receipt']['body']
                assert body['prompt']==token_ids and Path(response['model']).samefile(WEIGHT)
                assert all(body[v]==basis[v] for v in ('n_predict','temperature','grammar','seed','stop','cache_prompt'))
            counts.update(sent=int(letter is not None),refused=int(letter is None),input_tokens=n,output_tokens=k)
            points[key]=int(correct);arm_scores[arm]+=int(correct)
            items.append(dict(task=task,arm=arm,seed=seed,expected=target,actual=letter,correct=bool(correct),raw=h,small_native_parent=ph))
        diffs=[sum(points[t,'D_full',s]-points[t,'baseline',s] for s in SEEDS)/3 for t in tasks]
        paired=Counter(('both' if points[t,'D_full',s] and points[t,'baseline',s] else 'gained' if points[t,'D_full',s]
                       else 'lost' if points[t,'baseline',s] else 'neither') for t in tasks for s in SEEDS)
        ci=interval(diffs);rules[mode]=dict(arm_scores=arm_scores,per_arm=72,paired=paired,paired_accuracy_difference=sum(diffs)/24,
               paired_ci95=ci,noninferior=ci[0]>=-.05,superior=ci[0]>0,native=counts,evidence=end['regimes'][mode]['rows'],keys=items)
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),candidate=plan['candidate'],registration=end['registration'],
        sealed=ref(path),validated_same_product_sources=validated,supply=ref(SUPPLY),trial_weight=ref(TRIAL),model_sha256=HASH,margin=-.05,regimes=rules,
        measured_run=measured,model_server_cpu_seconds=sum(r['cpu_seconds'] for r in cost_rows),max_single_model_peak_bytes=max(r['peak_working_set_bytes'] for r in cost_rows),
        all_noninferior=all(r['noninferior'] for r in rules.values()),scope='Isolated alternative weight research, both arms use the same 1.5B. The separately sealed 0.5B decision remains its own result.'))


if __name__=='__main__':print(verify())
