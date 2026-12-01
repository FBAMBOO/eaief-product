"""Independently audit a merge trial's 21 budget and 18 full-slot native admission decisions."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_literal_layout_capacity_033 import inputs,FIELDS
from verify_system_literal_gate_030 import literal_ids,MODEL,vocabulary,decode
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_033 import inspect as legacy
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

START='<|im_start|>system\nCheck evidence, authority and prerequisites. Letter only.<|im_end|>\n<|im_start|>user\nRecords (metadata M, text T), question Q, options A/B/C:\n'
END='<|im_end|>\n<|im_start|>assistant\nThe best answer is '


def frame_or_legacy(prompt,doc,question,options):
    if not prompt.startswith(START):
        return legacy('033',prompt,doc,question,options)
    assert prompt.endswith(END)
    payload=prompt[len(START):-len(END)].encode();frames=[]
    while payload:
        head=re.match(rb'([MTRQABC])(0|[1-9][0-9]*):',payload);assert head
        end=head.end()+int(head[2]);field=payload[head.end():end].decode()
        assert payload[end:end+1]==b'\n'
        unescape=lambda x:'~' if x[0]=='~~' else chr(int(x[0][1:-1],16))
        frames.append((head[1].decode(),re.sub(r'~~|~[0-9a-f]+;',unescape,field)))
        payload=payload[end+1:]
    assert [k for k,v in frames]==['M','T','Q','A','B','C']
    attrs=json.loads(frames[0][1]);assert 'text' not in attrs
    assert dict(attrs,text=frames[1][1])=={k:doc[k] for k in FIELDS}
    assert frames[2][1]==question and [v for k,v in frames[3:]]==options
    return 'framed'


def verify(folder,parser=frame_or_legacy):
    area=Path(folder).resolve();native=area/'native';end=read(native/'end.json');plan=read(checked(end['registration']))
    scope=read(checked(plan['public']));raw=read(checked(end['raw']))
    assert plan['candidate']==raw['candidate']==ref(area/'candidate/EAIEF-REF.zip')
    originals={(g,*k):(h,q,d,o,n,receipt) for g,k,h,q,d,o,n,p,receipt in inputs() if not g.startswith('original_')}
    assert len(originals)==39;reference={(x['group'],*x['key']):x for x in scope}
    assert set(originals)<=set(reference)
    vocab=vocabulary(MODEL);stats={};rows=[];seen=set()
    for r in raw['observations']:
        key=(r['group'],*r['key']);assert key not in seen;seen.add(key);q=reference[key]
        [doc]=r['documents'];assert q['record']=={k:doc[k] for k in FIELDS}
        currently=r['initial'];withdrawn=r['withdrawn'];grant=r['grant']
        assert withdrawn['error_type']=='PermissionError' and withdrawn['receiver']==withdrawn['native']==[]
        assert grant['choice_options']==q['options'] and grant['token_budget']==q['available']+2 and grant['output_cap']==2
        prior=False
        if key in originals:
            h,question,docs,options,available,old_receipt=originals[key]
            assert h==q['origin'] and question==q['question'] and options==q['options'] and q['available']==available
            assert {k:docs[0][k] for k in FIELDS}==q['record'];prior=old_receipt is not None
        layout=parser(r['prompt'],doc,q['question'],q['options']);ids=literal_ids(r['prompt'])
        assert r['input_tokens']==len(ids) and decode(ids,vocab)==r['prompt'].encode()
        sent=bool(currently['receiver']);truncated=False
        if sent:
            [receipt]=currently['receiver'];[native_record]=currently['native'];delivery=currently['delivery'];response=delivery['response'];body=receipt['body']
            assert body['prompt']==ids and response['prompt']==r['prompt'] and response['tokens_evaluated']==len(ids)<=q['available']
            assert body['n_predict']==2 and body['seed']==q['seed'] and body['temperature']==0 and body['grammar']=='root ::= [ABC]'
            assert 0<response['tokens_predicted']<=2 and response['content'].strip() in ('A','B','C') and Path(response['model']).samefile(MODEL)
            assert receipt['sha256']==native_record['sha256']==delivery['body_sha256']==digest(wire(body))
            truncated=response['truncated']
        else:
            assert currently['receiver']==currently['native']==[] and currently['error_type']=='ValueError' and len(ids)>q['available']
        counts=stats.setdefault(key[0],Counter());counts.update(n=1,sent=int(sent),refused=int(not sent),
              needed_old_admissions=int(prior),lost=int(prior and not sent),restored_or_new=int(not prior and sent),
              literal_byte_match=1,view_roundtrip=1,withdrawn_zero=1,truncated=int(truncated))
        rows.append(dict(group=key[0],key=r['key'],source_origin=q['origin'],layout=layout,previously_sent=prior,sent=sent,
                    truncated=truncated,tokens=len(ids),tokens_sha256=digest(wire(ids)),utf8_sha256=digest(r['prompt'].encode())))
    assert seen==set(reference)
    return immutable(area/'review/independent-admission.json',dict(program=ref(Path(__file__).resolve()),registration=end['registration'],sealed=ref(native/'end.json'),
        candidate=plan['candidate'],parser=ref(Path(sys.modules[parser.__module__].__file__).resolve()),
        historical_keys=39,extra_controls=len(reference)-39,groups=stats,rows=rows,
        prior_admissions_preserved=not any(x['lost'] for x in stats.values()),native_truncations=sum(v['truncated'] for v in stats.values())))


if __name__=='__main__':print(verify(sys.argv[1]))
