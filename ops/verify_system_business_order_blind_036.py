"""Recompute the 035/036 matched interventions and closed-oracle fresh business judgments."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as grader
from verify_system_retrieval_gate_036 import inspect,expected_swap
from verify_system_literal_gate_030 import literal_ids,native,MODEL,vocabulary
from verify_system_business_order_seal_036 import BASE,PANEL,KEY,AAD
from verify_system_reuse import checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def solve(question,record,options):
    case=re.search(r'job-[0-9a-f]{8}',question)[0];src=question+'\n'+record;decision=2
    if question.startswith('Ticket exchange '):
        m=re.search('Current fare comparison for '+case+r': surrendered fare (\d+), replacement fare (\d+)\.',src)
        if m:decision=int(int(m[1])!=int(m[2]))
        verbs=('Settle','Open','Obtain')
    elif question.startswith('Stipend claim '):
        m=re.search('Current claim '+case+r': sponsorship day (\d+), enrollment day (\d+)\.',src)
        if m:decision=int(int(m[1])>int(m[2]))
        verbs=('Post','Send','Obtain')
    else:
        m=re.search('Signed return observation for '+case+r': seal (intact|broken)\.',src)
        if m:decision=int(m[1]=='broken')
        verbs=('Accept','Schedule','Obtain')
    [x]=[v for v in options if v.startswith(verbs[decision])]
    return x


def verify():
    run=BASE/'blind-native';seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']));commit=read(checked(reg['commitment']))
    assert commit['registered_at']<=reg['registered_at'] and commit['public']==reg['public']
    dev=read(checked(reg['development']));assert dev['eligible_for_subsequent_candidate'] and reg['host_profile']=='choice-1024-2'
    checked(reg['adapter']);checked(reg['runner']);checked(reg['native_worker']);checked(reg['unchanged_reference'])
    questions={q['id']:q for q in read(checked(reg['public']))};assert len(questions)==12
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={i:q['record'] for i,q in questions.items()}
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']==commit['model_sha256']
    versions=('035','036');vocab=vocabulary(MODEL);points={};costs={};raw={};wire={}
    saved=grader.native_tokens,grader.inspect_prompt,grader.solve
    try:
        grader.native_tokens,grader.inspect_prompt,grader.solve=literal_ids,inspect,solve
        for v in versions:
            points[v],costs[v]=grader.audit_raw(run,v,reg,end,questions,144);raw[v]={};wire[v]={}
            for f in read(checked(end['versions'][v]))['raw']:
                with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                    for i,m,a,s,data,h in db.execute('select id,mode,arm,seed,raw,sha256 from cells'):
                        k=i,m,a,s;assert h==points[v][k]['raw']==digest(data);r=json.loads(data);raw[v][k]=r
                        wire[v][k]=native('literal',r,vocab);assert wire[v][k]['exact']
        gold,released=grader.reopen_gold(PANEL,KEY,AAD,reg,seal);assert set(gold)==set(questions)
        scores,compared,items=grader.summarize(versions,questions,gold,points)
    finally:grader.native_tokens,grader.inspect_prompt,grader.solve=saved
    c=Counter();evidence=[]
    for k,old in raw['035'].items():
        new=raw['036'][k];assert all(old[f]==new[f] for f in ('documents','options','grant','statements'))
        assert new['prompt']==expected_swap(old['prompt'])
        changed=new['prompt']!=old['prompt'];a,b=old['receipt']['body'],new['receipt']['body']
        assert all(a[n]==b[n] for n in a if n!='prompt')
        if not changed:assert a==b and old['delivery']['response']['content']==new['delivery']['response']['content']
        c.update(n=1,source_equal=1,ordered_blocks_changed=int(changed),tokens_identical=int(a==b),same_prediction=int(points['035'][k]['choice']==points['036'][k]['choice']))
        evidence.append(dict(id=k[0],mode=k[1],arm=k[2],seed=k[3],ordered_blocks_changed=changed,wire={v:wire[v][k] for v in versions}))
    return immutable(BASE/'review/blind-fresh.json',dict(program=ref(Path(__file__).resolve()),independent_parser=ref(Path(__file__).with_name('verify_system_retrieval_gate_036.py')),
        registration=end['registration'],sealed=seal,development=reg['development'],oracle_release=released,candidates=reg['candidates'],model_sha256=reg['weights'],
        results=scores,comparisons=compared,costs=costs,items=items,fidelity=c,wire_observations=evidence,
        blind_noninferior_in_both=all(compared[m]['contrasts']['036_retrieval']['noninferior'] for m in compared),
        scope='New synthetic business-state transfer on three domain clusters. Matched source, capabilities, presentation order and model settings are checked independently.'))


if __name__=='__main__':print(verify())
