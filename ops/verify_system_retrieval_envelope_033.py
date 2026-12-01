"""Independently audit matched content, order and instruction interventions on discordant 033 keys."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import file_digest
from itertools import product
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_gate_033 import inspect
from verify_system_literal_gate_030 import MODEL,vocabulary,decode,native_tokens
from verify_system_original_quality_025 import load
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033';AREA=BASE/'envelope-diagnosis'
USER='<|im_end|>\n<|im_start|>user\n'
NOTE=' Use each record only for the facts or scope it establishes.'
Q='Question:\n';R='Authorized records:\nSource text:\n';ATTR='\nSource attributes: '
LEVELS=(('empty','data'),('rows_first','question_first'),('plain','extended'))
FACTORS=('content','order','instruction')


def parse_treatment(text,which,doc,question,options,full):
    content,order,instruction=which
    reference_header,reference_message=full.split(USER)
    assert reference_header.endswith(NOTE)
    head,message=text.split(USER);assert head==(reference_header if instruction=='extended' else reference_header[:-len(NOTE)])
    blocks,tail=message.rsplit('\nOptions:\n',1);full_blocks,full_tail=reference_message.rsplit('\nOptions:\n',1)
    assert tail==full_tail
    lines,assistant=tail.split('<|im_end|>\n<|im_start|>assistant\n');assert assistant=='The best answer is '
    choices=lines.splitlines();assert len(choices)==3 and [v[:3] for v in choices]==['A. ','B. ','C. '] and [json.loads(v[3:]) for v in choices]==options
    full_question,full_records=full_blocks.split('\n'+R,1)
    if order=='question_first':
        quoted,rec=blocks.split('\n'+R,1)
    else:
        rec,quoted=blocks.rsplit('\n'+Q,1);assert rec.startswith(R);rec=rec[len(R):];quoted=Q+quoted
    assert quoted==full_question and quoted.startswith(Q) and json.loads(quoted[len(Q):])==question
    data,metadata=rec.rsplit(ATTR,1);original_data,original_metadata=full_records.rsplit(ATTR,1)
    assert metadata==original_metadata and json.loads(metadata)=={k:doc[k] for k in ('kind','known','root','scope','unit','valid_from','valid_until')}
    assert data==(original_data if content=='data' else '| No retrieved records.')
    assert all(line.startswith('| ') for line in data.split('\n'))
    escaped='\n'.join(v[2:] for v in data.split('\n'));esc={r'\\':'\\',r'\r':'\r',r'\u003c':'<',r'\u003e':'>'}
    original=re.sub(r'\\(?:\\|r|u003c|u003e)',lambda m:esc[m[0]],escaped)
    assert original==(doc['text'] if content=='data' else 'No retrieved records.')
    return digest(original.encode())


def verify():
    end_file=AREA/'end.json';end=read(end_file);plan=read(checked(end['registration']))
    assert plan['original']==ref(BASE/'review/overall-gate.json');original=read(checked(plan['original']))
    checked(plan['program']);with_vocab=vocabulary(MODEL)
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==original['model_sha256']==plan['model_sha256']
    purposes={k:'_'.join(k) for k in product(*LEVELS)}
    conditions={'baseline_original','full_original',*purposes.values()};assert set(plan['conditions'])==conditions
    expected_keys=set();seen=set();result=[];aggregate=defaultdict(Counter)
    primary=read(checked(original['registration']));metadata=read(checked(primary['public_metadata']))
    with closing(sqlite3.connect(checked(end['raw']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        for mode,panel in original['regimes'].items():
            rows=load(panel['evidence']);marks={(r['task'],r['arm'],r['seed']):r for r in panel['keys']}
            for (t,arm,s),f in marks.items():
                if arm!='D_full':continue
                b=marks[t,'baseline',s]
                if b['correct']==f['correct']:continue
                key=mode,t,s;expected_keys.add(key);polarity='harm' if b['correct'] else 'gain'
                old,full=rows[t,'baseline',s][1],rows[t,arm,s][1];assert b['raw']==rows[t,'baseline',s][0] and f['raw']==rows[t,arm,s][0]
                q=metadata[t]['prompt']+' Choose the outcome consistent with this request and the scoped records.'
                for data in (old,full):inspect('033',data['prompt'],data['evidence'][0],q,data['options'])
                assert old['options']==full['options'] and b['expected']==f['expected']
                points={};letters={};pins={};timings={};source_hashes={};render_bytes=Counter()
                for condition,start,finish,blob,h in db.execute('select condition,started,finished,raw,sha256 from cells where mode=? and task=? and seed=?',key):
                    assert condition in conditions and digest(blob)==h and plan['registered_at']<=start<=finish<=end['finished'];seen.add((*key,condition))
                    r=json.loads(blob);out=r['response'];body=r['body'];prompt=r['prompt'];ids=body['prompt']
                    assert r['submitted_sha256']==digest(wire(body)) and {k:v for k,v in body.items() if k!='prompt'}=={k:v for k,v in full['receipt']['body'].items() if k!='prompt'}
                    assert body['seed']==s and body['n_predict']==2 and body['grammar']=='root ::= [ABC]' and body['temperature']==0 and body['stop']==['\n'] and not body['cache_prompt']
                    assert ids==native_tokens(prompt) and len(ids)==out['tokens_evaluated'] and len(ids)+2<=1024 and 0<out['tokens_predicted']<=2
                    assert not out['truncated'] and Path(out['model']).samefile(MODEL) and decode(ids,with_vocab)==out['prompt'].encode()
                    render_bytes['exact']+=int(out['prompt']==prompt)
                    letter=out['content'].strip();assert letter in ('A','B','C')
                    pins[condition]=h;points[condition]=letter==f['expected'];letters[condition]=letter;timings[condition]=(start,finish)
                    if condition in ('baseline_original','full_original'):
                        row=old if condition=='baseline_original' else full;mark=b if condition=='baseline_original' else f
                        assert row['prompt']==prompt and body==row['receipt']['body'] and letter==mark['actual'] and points[condition]==mark['correct']
                    else:
                        [axes]=[k for k,name in purposes.items() if name==condition]
                        source_hashes[condition]=parse_treatment(prompt,axes,full['evidence'][0],q,full['options'],full['prompt'])
                        if axes==('data','question_first','extended'):assert prompt==full['prompt'] and body==full['receipt']['body'] and letter==f['actual']
                assert set(points)==conditions
                contrasts={}
                for axis,name in enumerate(FACTORS):
                    pairs=[]
                    for left,lname in purposes.items():
                        if left[axis]!=LEVELS[axis][0]:continue
                        right=list(left);right[axis]=LEVELS[axis][1];rname=purposes[tuple(right)]
                        diff=int(points[rname])-int(points[lname]);flipped=letters[rname]!=letters[lname]
                        pairs.append(dict(reference=lname,treatment=rname,delta=diff,letter_changed=flipped))
                        aggregate[mode+'/'+polarity+'/'+name].update(contrasts=1,improved=int(diff>0),worsened=int(diff<0),unchanged=int(diff==0),letter_changed=int(flipped))
                    contrasts[name]=pairs
                matched='empty_question_first_extended'
                result.append(dict(mode=mode,task=t,seed=s,original_result=polarity,expected=f['expected'],options=full['options'],true_source_sha256=digest(full['evidence'][0]['text'].encode()),
                    source_pins=full['source_pins'],source_operations=full['operations'],original_baseline=b['raw'],original_full=f['raw'],
                    same_full_envelope_content_delta=int(points['data_question_first_extended'])-int(points[matched]),actual_letters=letters,
                    correct=points,source_hashes=source_hashes,contrasts=contrasts,raw=pins,timing=timings,exact_model_echo=render_bytes['exact']))
        assert set(map(tuple,plan['keys']))==expected_keys and len(seen)==db.execute('select count(*) from cells').fetchone()[0]==len(result)*10
    return immutable(AREA/'review.json',dict(program=ref(Path(__file__).resolve()),registration=end['registration'],sealed=ref(end_file),raw=end['raw'],
        original=plan['original'],weights=plan['model_sha256'],discordant_keys=len(result),native_calls=len(seen),population='All and only discordant 033 task/seed pairs within each regime.',
        factors='Content adds full observations against the same full metadata and empty body. Order moves question after records to before them. Instruction appends the standard full instruction sentence. Each controlled comparison holds the other two axes fixed. Conditional contrasts on selected discordances do not estimate whole-population effects or qualify a release.',
        totals=aggregate,cases=result))


if __name__=='__main__':print(verify())
