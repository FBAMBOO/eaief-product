"""Score both frozen wire interpretations and decode the received Qwen IDs directly to bytes."""
from collections import Counter
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_retrieval_gate_031 import ARM,MODES,SEEDS,MODEL,native_tokens,inspect_prompt,interval
from verify_system_original_quality_025 import load,score
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033/literal-030';VERSIONS=('030','literal')


@lru_cache(maxsize=512)
def literal_ids(prompt):
    return json.loads(subprocess.run([TOKENIZER,'-m',MODEL,'--stdin','--ids','--no-bos','--no-escape'],input=prompt.encode(),capture_output=True,check=True).stdout)


def native(version,r,vocab):
    rendered=r['prompt'].encode();ids=(literal_ids if version=='literal' else native_tokens)(r['prompt'])
    assert len(ids)==r['submitted_tokens']
    observed=decode(ids,vocab);sent=r['receipt'] is not None
    if sent:
        assert r['receipt']['body']['prompt']==ids and Path(r['delivery']['response']['model']).samefile(MODEL)
        assert r['delivery']['response']['prompt'].encode()==observed
    else:assert len(ids)+2>1024
    return dict(rendered_sha256=digest(rendered),native_bytes_sha256=digest(observed),token_ids_sha256=digest(wire(ids)),
        utf8_bytes=len(rendered),native_bytes=len(observed),input_tokens=len(ids),exact=observed==rendered,sent=sent)


def metrics(tasks,points):
    counts=Counter();paired=Counter();harms=[];wins=[]
    for t in tasks:
        for s in SEEDS:
            full,base=(points[t,a,s] for a in ARM);counts.update(D_full=full,baseline=base)
            paired['both' if full and base else 'gained' if full else 'lost' if base else 'neither']+=1
            if full!=base:(wins if full else harms).append([t,s])
    ds=[sum(points[t,'D_full',s]-points[t,'baseline',s] for s in SEEDS)/3 for t in tasks];ci=interval(ds)
    return dict(arm_scores=counts,paired=paired,per_arm=72,paired_accuracy_difference=sum(ds)/len(ds),paired_ci95=ci,
                noninferior=ci[0]>=-.05,superior=ci[0]>0,harms=harms,gains=wins)


def verify():
    ep=BASE/'gate/end.json';end=read(ep);reg=read(checked(end['registration']));prior=read(checked(reg['previous_gate']))
    op=read(checked(prior['registration']));historical=ref(OUT.parent/'remediation-030/review/overall-gate.json')
    assert reg['sources']==op['sources'] and reg['parent_protocol']==prior['registration'] and reg['candidate']==end['candidate']
    assert reg['candidate']==read(checked(reg['product_build']))['candidate'] and op['candidate']==read(checked(historical))['candidate']
    vocab=vocabulary(MODEL);metadata=read(checked(reg['public_metadata']));regimes={}
    with MODEL.open('rb') as f:weight=file_digest(f,'sha256').hexdigest()
    for m in MODES:
        legacy=load(prior['regimes'][m]['rows']);observed=load(end['regimes'][m]['rows'])
        protocol=read(checked(reg['sources'][m]['parent']));tasks=sorted(read(checked(protocol['population']))['task_ids'])
        assert weight==protocol['model_sha256'] and len(tasks)==24 and protocol['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        assert '10000 bootstrap repetitions seeded 9246' in protocol['rule'] and 'at least -0.05' in protocol['rule']
        assert set(legacy)==set(observed)=={(t,a,s) for t in tasks for a in ARM for s in SEEDS}
        assert [r['sha256'] for r in end['regimes'][m]['sources']]==[r['sha256'] for r in prior['regimes'][m]['sources']]
        official={t['id']:t['expected'] for t in read(checked(protocol['standard']))['tasks']};expected=read(checked(protocol['preexisting_key']))
        points={v:{} for v in VERSIONS};fidelity={v:{a:Counter() for a in ARM} for v in VERSIONS}
        keys=[];transitions={a:Counter() for a in ARM}
        for key,(new_hash,r,start,finish) in sorted(observed.items()):
            task,arm,seed=key;old_sha,o,_,_=legacy[key]
            assert all(r[k]==o[k] for k in ('prompt','evidence','options','source_length','source_pins','operations','parent_raw_sha256'))
            assert reg['registered_at']<=start<=finish<=end['finished']
            confirm=expected[task][str(seed)];assert r['options']['ABC'.index(confirm)]==official[task]
            inspect_prompt('030',r['prompt'],r['evidence'][0],metadata[task]['prompt']+' Choose the outcome consistent with this request and the scoped records.',r['options'])
            d={}
            for version,x,h in [('030',o,old_sha),('literal',r,new_hash)]:
                letter,correct,n,k=score(x,key,confirm);encoded=native(version,x,vocab);points[version][key]=int(correct)
                d[version]=dict(raw=h,actual=letter,correct=bool(correct),**encoded)
                fidelity[version][arm].update(keys=1,sent=int(encoded['sent']),exact_bytes=int(encoded['exact']),different_bytes=int(not encoded['exact']))
            if o['receipt'] and r['receipt']:
                a,b=o['receipt']['body'],r['receipt']['body'];assert all(a[k]==b[k] for k in ('n_predict','temperature','grammar','seed','stop','cache_prompt'))
            transitions[arm].update(gained=int(d['literal']['correct'] and not d['030']['correct']),
                lost=int(d['030']['correct'] and not d['literal']['correct']),
                same_ids=int(d['030']['token_ids_sha256']==d['literal']['token_ids_sha256']),
                same_choice=int(d['030']['actual']==d['literal']['actual']))
            keys.append(dict(task=task,arm=arm,seed=seed,expected=confirm,observations=d))
        scores={v:metrics(tasks,points[v]) for v in VERSIONS}
        prior_harms=scores['030']['harms'];assert sorted(prior_harms)==sorted([['T-AC-07',44],['T02',43],['T03',42]])
        status=[dict(task=t,seed=s,old_full=points['030'][t,'D_full',s],new_full=points['literal'][t,'D_full',s],
                 old_baseline=points['030'][t,'baseline',s],new_baseline=points['literal'][t,'baseline',s]) for t,s in prior_harms]
        regimes[m]=dict(**scores['literal'],historical=scores['030'],fidelity=fidelity,changes=transitions,
                        earlier_harms=status,evidence=end['regimes'][m]['rows'],keys=keys)
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),vocabulary_decoder=ref(Path(__file__).with_name('verify_system_native_render_bytes.py')),
        sealed=ref(ep),registration=end['registration'],previous_gate=reg['previous_gate'],candidate=reg['candidate'],history=historical,model_sha256=weight,
        margin=-.05,regimes=regimes,all_noninferior=all(x['noninferior'] for x in regimes.values()),
        all_literal_bytes_exact=all(x['fidelity']['literal'][a]['different_bytes']==0 for x in regimes.values() for a in ARM),
        scope='A separately sealed 030 renderer/weight package with only the native stdin escape flag changed. Local GGUF byte-level decoder is independent of CLI option parsing; native completion echoes are checked directly.'))


if __name__=='__main__':print(verify())
