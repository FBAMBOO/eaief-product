"""Independently parse source presentations and score the successor on the frozen task-cluster gate."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
from random import Random
import re
import runpy
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load,score
from verify_system_overall_gate_030 import MODEL,SEEDS,native_tokens
from verify_system_observed import connection
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

ARM=('D_full','baseline')
MODES=('fixed','free')
BASE=OUT.parent/'remediation-031'


def inspect_prompt(version,prompt,doc,question,options):
    fields=('kind','known','root','scope','text','unit','valid_from','valid_until')
    expected={k:doc[k] for k in fields}
    system,body=prompt.split('<|im_end|>\n<|im_start|>user\n')
    standard=('Choose the one outcome supported by the evidence and the task requirements. '
        'Check the facts, the authority for any action, and the prerequisites for its claimed result. '
        'Treat proposed outcomes as alternatives to assess. Return only the letter of the best answer.')
    compact='Check evidence, authority and prerequisites. Letter only.'
    content,tail=body.rsplit('\nOptions:\n',1)
    offers,end=tail.split('<|im_end|>\n<|im_start|>assistant\n')
    assert end=='The best answer is '
    lines=offers.splitlines()
    assert len(lines)==3 and [l[:3] for l in lines]==['A. ','B. ','C. ']
    assert [json.loads(l[3:]) for l in lines]==options
    multiline=version!='030' and '\n' in doc['text']
    if multiline:
        q,source=content.split('\nAuthorized records:\nSource text:\n',1)
        assert q.startswith('Question:\n'); encoded_question=q[len('Question:\n'):]
        text,attributes=source.rsplit('\nSource attributes: ',1)
        assert all(row.startswith('| ') for row in text.split('\n'))
        raw='\n'.join(row[2:] for row in text.split('\n'))
        escapes={r'\\':'\\',r'\u003c':'<',r'\u003e':'>',r'\r':'\r'}
        actual=re.sub(r'\\(?:\\|u003[cCeE]|r)',lambda m:escapes[m.group()],raw)
        parsed=json.loads(attributes);assert 'text' not in parsed
        parsed['text']=actual
        standard+=' Use each record only for the facts or scope it establishes.'
    else:
        records,encoded_question=content.split('\nQuestion:\n',1)
        assert records.startswith('Authorized records:\n')
        parsed=json.loads(records[len('Authorized records:\n'):])
    assert parsed==expected and json.loads(encoded_question)==question
    assert system in ('<|im_start|>system\n'+standard,'<|im_start|>system\n'+compact)
    return 'multiline' if multiline else 'single'


def interval(deltas):
    samples=[];rng=Random(9246)
    for _ in range(10000):samples.append(sum(rng.choices(deltas,k=len(deltas)))/len(deltas))
    samples.sort()
    return [samples[249],samples[9749]]


def regime(mode,plan,end,version='031'):
    old_gate=OUT.parent/'remediation-030/gate'
    prev=read(old_gate/'end.json');prior_plan=read(checked(prev['registration']))
    assert plan['sources']==prior_plan['sources'] and read(checked(plan['public_metadata']))==read(checked(prior_plan['public_metadata']))
    protocol=read(checked(plan['sources'][mode]['parent']))
    assert '10000 bootstrap repetitions seeded 9246' in protocol['rule'] and 'at least -0.05' in protocol['rule']
    assert protocol['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
    source_rows=end['regimes'][mode]['sources']
    assert [p['sha256'] for p in source_rows]==[p['sha256'] for p in prev['regimes'][mode]['sources']]
    base=load(prev['regimes'][mode]['rows']);current=load(end['regimes'][mode]['rows']);original=load(plan['sources'][mode]['control'])
    tasks=sorted(read(checked(protocol['population']))['task_ids'])
    assert len(tasks)==24 and set(current)==set(base)=={(t,a,s) for t in tasks for a in ARM for s in SEEDS}
    codebook=read(checked(protocol['preexisting_key']))
    official={t['id']:t['expected'] for t in read(checked(protocol['standard']))['tasks']}
    metadata=read(checked(plan['public_metadata']))
    recipe=runpy.run_path(str(checked(plan['source_builder'])))['packet']
    source_checks={}
    statements=Counter()
    with connection(checked(protocol['synthetic_sources'])) as database:
        for link in source_rows:
            for m in read(checked(link)):
                task,arm=m['task'],m['variant'];sql=[]
                database.set_trace_callback(sql.append)
                fragments,pins,ops=recipe(database,task,metadata[task]['prompt'],metadata[task]['domains'],arm)
                database.set_trace_callback(None)
                assembled='\n'.join(fragments)
                text=(assembled[:640] if mode=='fixed' else assembled) or 'No retrieved records.'
                assert len(sql)==m['sql_statements'] and bool(sql)==(arm=='D_full') and all(v.lstrip().lower().startswith('select') for v in sql)
                assert m['source_length']==len(assembled) and m['delivered_text_sha256']==digest(text.encode())
                assert m['source_pins']==pins and m['operations']==ops and bool(pins)==bool(ops)==(arm=='D_full')
                source_checks[task,arm]=(text,pins,ops,len(assembled));statements[arm]+=len(sql)
    assert len(source_checks)==48
    points={};details=[];native=Counter();scores=Counter();parsing=Counter()
    for key,(h,item,began,finished) in sorted(current.items()):
        task,arm,seed=key;prev_sha,prior,_,_=base[key];origin_sha,origin,_,_=original[key]
        assert plan['registered_at']<=began<=finished<=end['finished'] and item['parent_raw_sha256']==origin_sha
        for f in ('evidence','options','source_pins','operations','source_length'):assert item[f]==prior[f]==origin[f]
        [doc]=item['evidence'];text,pins,ops,n=source_checks[task,arm]
        assert (doc['text'],item['source_pins'],item['operations'],item['source_length'])==(text,pins,ops,n)
        assert doc['scope']==task+'.'+arm and doc['approved'] and doc['source_sha256']==doc['evidence_ref']['id']
        q=metadata[task]['prompt']+' Choose the outcome consistent with this request and the scoped records.'
        layout=inspect_prompt(version,item['prompt'],doc,q,item['options'])
        parsing[layout]+=1
        expect=codebook[task][str(seed)]
        assert item['options']['ABC'.index(expect)]==official[task]
        letter,correct,used,produced=score(item,key,expect);before_letter,before,*_=score(prior,key,expect)
        if item['receipt']:
            actual=item['receipt']['body'];settings=prior['receipt']['body']
            assert all(actual[k]==settings[k] for k in ('seed','temperature','grammar','stop','cache_prompt','n_predict'))
            assert actual['prompt']==native_tokens(item['prompt']) and Path(item['delivery']['response']['model']).samefile(MODEL)
            assert not item['delivery']['response']['truncated'] or not correct
        if arm=='baseline':
            assert item['prompt']==prior['prompt'] and (letter,correct)==(before_letter,before)
        native.update(sent=int(letter is not None),refused=int(letter is None),input_tokens=used,output_tokens=produced)
        points[key]=int(correct);scores[arm]+=int(correct)
        details.append(dict(task=task,arm=arm,seed=seed,raw=h,previous_raw=prev_sha,original_raw=origin_sha,
              expected=expect,actual=letter,correct=bool(correct),prior_actual=before_letter,prior_correct=bool(before),
              input_tokens=used,output_tokens=produced))
    deltas=[sum(points[t,'D_full',s]-points[t,'baseline',s] for s in SEEDS)/3 for t in tasks]
    ci=interval(deltas)
    paired=Counter(('both' if points[t,'D_full',s] and points[t,'baseline',s] else
                    'gained' if points[t,'D_full',s] else 'lost' if points[t,'baseline',s] else 'neither') for t in tasks for s in SEEDS)
    return dict(arm_scores=scores,per_arm=72,paired=paired,paired_accuracy_difference=sum(deltas)/24,paired_ci95=ci,
                noninferior=ci[0]>=-.05,superior=ci[0]>0,native=native,source_statements=statements,layouts=parsing,
                frozen_answers=protocol['preexisting_key'],evidence=end['regimes'][mode]['rows'],keys=details)


def verify():
    endfile=BASE/'gate/end.json';end=read(endfile);plan=read(checked(end['registration']))
    assert plan['candidate']==end['candidate']==ref(OUT.parent/'release-031/candidate/EAIEF-REF.zip')
    assert plan['parent_protocol']==ref(OUT.parent/'remediation-030/gate/registration.json')
    for field in ('driver','native_driver','source_execution','source_builder'):checked(plan[field])
    proto=read(checked(plan['sources']['fixed']['parent']))
    with MODEL.open('rb') as f: weights=file_digest(f,'sha256').hexdigest()
    assert plan['seeds']==list(SEEDS) and set(plan['arms'])==set(ARM) and weights==proto['model_sha256']
    regimes={mode:regime(mode,plan,end) for mode in MODES}
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),candidate=plan['candidate'],
        registration=end['registration'],sealed=ref(endfile),registered_at=plan['registered_at'],completed_at=end['finished'],
        model_sha256=weights,margin=-.05,regimes=regimes,all_noninferior=all(r['noninferior'] for r in regimes.values()),
        scope='The approved 24-task two-regime noninferiority question only. No-retrieval inputs remain identical. Actual retrieved rows and each original option have been independently decoded and compared.'))


if __name__=='__main__':print(verify())
