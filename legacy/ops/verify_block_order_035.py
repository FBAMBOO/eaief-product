"""Audit the public development study, its paired counterfactuals and its exact archive-level scope."""
from collections import Counter,defaultdict
from hashlib import file_digest,sha256
from itertools import combinations
import json
from pathlib import Path
import sys
from types import ModuleType
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent;AREA=BASE/'remediation-034/block-order-development'
ARMS=('ordinary','swap','no_retrieval')
MEMBER='src/eaief/context/choices.py';FRAME='src/eaief/context/framed_choice.py'
BEFORE=b'    if expanded and not sectioned:\n';AFTER=b'    if expanded and not sectioned and compact:\n'


def renderers(zip_path):
    package=ModuleType('_public_block_verification');package.__path__=[]
    sys.modules[package.__name__]=package
    module=ModuleType(package.__name__+'.framed_choice')
    with ZipFile(zip_path) as z:
        exec(compile(z.read(FRAME),FRAME,'exec'),module.__dict__)
        raw=z.read(MEMBER);assert raw.count(BEFORE)==1
    sys.modules[module.__name__]=module
    functions=[]
    for b in (raw,raw.replace(BEFORE,AFTER)):
        environment={'__package__':package.__name__};exec(compile(b,MEMBER,'exec'),environment)
        functions.append(environment['choice_prompt'])
    return raw,*functions


def wire(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':'))


def verify():
    seal=ref(AREA/'end.json');execution=read(checked(seal))
    reg=execution['registration'];plan=read(checked(reg));checked(plan['driver'])
    archive=checked(plan['candidate']);assert archive==BASE/'release-034/candidate/EAIEF-REF.zip'
    raw,original,swapped=renderers(archive)
    successor=ref(BASE/'release-035/candidate/EAIEF-REF.zip')
    with ZipFile(archive) as old,ZipFile(checked(successor)) as new:
        for member in (MEMBER,FRAME,'tests/context/native_model.py','src/eaief/context/__init__.py'):
            assert old.read(member)==new.read(member)
        assert all(sha256(old.read(n)).hexdigest()==v for n,v in plan['member_hashes'].items())
    public=read(checked(plan['public']));display={x['id']:x for x in public};sources={};expected_prompts={}
    for dataset,pin in plan['sources'].items():
        for q in read(checked(pin)):
            public_id=sha256((dataset+'|'+q['id']).encode()).hexdigest()[:24]
            keys=q['id'].split('-');domain=keys[-3];state,rotation=map(int,keys[-2:])
            doc=q.get('doc',q.get('document'));opts=q['options'];last=doc['text'].splitlines()[-1]
            assert display[public_id]==dict(id=public_id,question=q['question'],doc=doc,options=opts)
            body=json.loads(last[last.index('{'):])
            if dataset=='current':
                assert body.pop('current') is True and len(body)==1
                target,=body.values();assert opts['ABC'.index(q['gold'])]==target
            else:
                assert q['domain']==domain and q['state']==state and (state==2)==(q['key'] not in body['released'])
                target=body['released'].get(q['key'],'The released record does not specify the requested field.')
                assert q['expected']==target
            assert target in opts and public_id not in sources
            sources[public_id]=(dataset,domain,state,rotation,target,opts)
            arguments=(q['question'],[wire(doc)],opts)
            baseline=(q['question'],[wire(dict(doc,text='No retrieved records.'))],opts)
            a,b=original(*arguments),swapped(*arguments);assert a!=b
            for kwargs in (dict(compact=True),dict(expand=False),dict(expand=False,compact=True),dict(sectioned=True),dict(sectioned=True,compact=True)):
                assert original(*arguments,**kwargs)==swapped(*arguments,**kwargs)
            assert original(*baseline)==swapped(*baseline)
            before,after=a.split('<|im_start|>user\n',1);qb,remaining=after.split('\nAuthorized records:\n',1)
            rb,choices=remaining.rsplit('\nOptions:\n',1)
            assert b==before+'<|im_start|>user\nAuthorized records:\n'+rb+'\n'+qb+'\nOptions:\n'+choices
            expected_prompts[public_id]=dict(ordinary=a,swap=b,no_retrieval=original(*baseline))
    assert len(sources)==len(display)==len(public)==90 and Counter(q[0] for q in sources.values())==dict(current=36,released=54)
    observations={};usage=defaultdict(Counter);ids=set();earliest=None
    paths=[checked(p) for p in execution['native']];assert len(paths)==len(set(paths))==270
    model=Path(read(paths[0])['response']['model'])
    with model.open('rb') as file:assert file_digest(file,'sha256').hexdigest()==plan['weight_sha256']
    vocab=vocabulary(model)
    for path in paths:
        rec=read(path);key,arm=rec['id'],rec['arm'];resp=rec['response'];b=rec['body'];ids.add(key)
        assert arm in ARMS and path.name==f'{key}-{arm}.json'
        assert plan['registered_at']<=rec['started']<=rec['finished']<=execution['finished'];earliest=min(earliest or rec['started'],rec['started'])
        assert Path(resp['model']).samefile(model) and b==dict(prompt=b['prompt'],n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n'])
        assert rec['prompt']==expected_prompts[key][arm]==resp['prompt']
        assert decode(b['prompt'],vocab)==rec['prompt'].encode()
        n,m=resp['tokens_evaluated'],resp['tokens_predicted']
        assert n==len(b['prompt']) and n+2<=1024 and 1<=m<=2 and resp['timings']['predicted_n']==m
        letter=resp['content'].strip();assert letter in ('A','B','C')
        ds,domain,state,rotation,target,opts=sources[key]
        k=(ds,domain,state,rotation,arm);assert k not in observations
        answer=opts['ABC'.index(letter)] if not resp['truncated'] else None
        observations[k]=(answer==target,answer)
        u=usage[arm];u.update(calls=1,input_tokens=n,output_tokens=m,truncated=int(bool(resp['truncated'])),
            eos=int(resp['stop_type']=='eos'),native_prompt_ms=resp['timings']['prompt_ms'],native_output_ms=resp['timings']['predicted_ms'])
        u['max_input_tokens']=max(u['max_input_tokens'],n)
    assert set(sources)==ids and len(observations)==270
    corrections=ref(AREA/'pair-count-correction.json');amend=read(checked(corrections))
    assert amend['registration']==reg and amend['enumerated_pairs']==dict(current=18,released=18)
    datasets={};delta={}
    for ds in ('current','released'):
        domains={x[1] for x in observations if x[0]==ds};states=range(2 if ds=='current' else 3);rotations=range(3)
        assert len(domains)==6
        groups={};pair_deltas=[]
        for arm in ARMS:
            hits=lambda d,s,r:observations[ds,d,s,r,arm][0]
            responses=lambda d,s:{observations[ds,d,s,r,arm][1] for r in rotations}
            groups[arm]=dict(correct=sum(hits(d,s,r) for d in domains for s in states for r in rotations),
                opposite_pairs_both_correct=sum(hits(d,0,r) and hits(d,1,r) for d in domains for r in rotations),
                opposite_answer_changed=sum(observations[ds,d,0,r,arm][1]!=observations[ds,d,1,r,arm][1] for d in domains for r in rotations),
                semantic_answer_same_all_three_rotations=sum(len(responses(d,s))==1 and None not in responses(d,s) for d in domains for s in states),
                all_three_rotations_correct=sum(all(hits(d,s,r) for r in rotations) for d in domains for s in states),
                missing_field_hits=sum(hits(d,2,r) for d in domains for r in rotations) if ds=='released' else None)
        for d in sorted(domains):
            for r in rotations:
                both=lambda arm:int(all(observations[ds,d,s,r,arm][0] for s in (0,1)))
                pair_deltas.append(both('swap')-both('ordinary'))
        delta[ds]=groups['swap']['correct']-groups['ordinary']['correct']
        changes=Counter((observations[ds,d,s,r,'ordinary'][0],observations[ds,d,s,r,'swap'][0]) for d in domains for s in states for r in rotations)
        datasets[ds]=dict(items=6*len(states)*3,opposite_state_pairs=18,rotation_groups=6*len(states),arms=groups,score_delta=delta[ds],
                          formerly_wrong_now_correct=changes[False,True],formerly_correct_now_wrong=changes[True,False],double_correct_pair_delta=sum(pair_deltas))
        if ds=='current':
            possible=Counter(sum(part) for part in combinations(pair_deltas,12))
            datasets[ds]['original_12_pair_sensitivity']=dict(subsets=sum(possible.values()),least=min(possible),greatest=max(possible),
                nondeclining=sum(c for v,c in possible.items() if v>=0),declining=sum(c for v,c in possible.items() if v<0))
    criteria=dict(strict_overall_gain=sum(delta.values())>0,neither_dataset_declines=min(delta.values())>=0,
                  neither_complete_counterfactual_pair_set_declines=all(q['double_correct_pair_delta']>=0 for q in datasets.values()))
    return immutable(AREA/'review.json',dict(program=ref(Path(__file__).resolve()),native_seal=seal,registration=reg,candidate=plan['candidate'],
        same_renderer_in=successor,sources=plan['sources'],inputs=90,observations=len(observations),first_observation_started=earliest,
        count_erratum=corrections,erratum_after_first_observation_started=amend['registered_at']>earliest,uses_all_predeclared_domain_rotation_keys=True,
        datasets=datasets,native_usage=usage,criteria=criteria,eligible_for_next_isolated_candidate=all(criteria.values()),
        suggested_exact_change=dict(member=MEMBER,old_line=BEFORE.decode().strip(),new_line=AFTER.decode().strip(),
            prior_sha256=sha256(raw).hexdigest(),new_sha256=sha256(raw.replace(BEFORE,AFTER)).hexdigest(),
            scope='Only the expanded multiline non-compact, non-sectioned full layout swaps the two complete blocks; other layouts and single-line controls are byte-identical. Downstream fit/admission still requires a real candidate regression.'),
        material='Only 36 public development decisions with opposing current values and 54 public decisions with released or missing fields; one original source record per key. No-retrieval keeps the metadata envelope, substitutes the fixed no-record text and is observed once per key.'))


if __name__=='__main__':print(verify())
