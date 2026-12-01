"""Recompute semantic, native-input equivalence and real admission evidence for the merge."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as old
from verify_system_retrieval_gate_033 import inspect
from verify_system_retrieval_seal_033 import BASE,PANEL,KEY,AAD
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def solve(q,text,opts):
    ident=re.search(r'\b[A-F0-9]{8}\b',q)[0];source=q+'\n'+text;answer=2
    if q.startswith('Order '):
        limit=int(re.search(r'at most (\d+)',q)[1]);hit=re.search('Weigh ticket for '+ident+r': (\d+) kilograms',source)
        if hit:answer=int(int(hit[1])>limit)
        prefixes=('Assign','Reserve','Obtain')
    elif q.startswith('Instrument '):
        limit=int(re.search(r'limit of (\d+)',q)[1]);hit=re.search('Current calibration of '+ident+r': error (\d+)',source)
        if hit:answer=int(int(hit[1])>limit)
        prefixes=('Return','Send','Obtain')
    else:
        hit=re.search('Permit register for '+ident+r': current venue is (listed|unlisted)\.',source)
        if hit:answer=int(hit[1]=='unlisted')
        prefixes=('Confirm','Request','Obtain')
    [option]=[o for o in opts if o.startswith(prefixes[answer])]
    return option


def audit(run,v,questions):
    end=read(run/'end.json');reg=read(checked(end['registration']));commit=read(checked(reg['commitment']))
    assert commit['public']==reg['public'] and commit['registered_at']<=reg['registered_at']
    checked(reg['runner']);checked(reg['native_runner'])
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in questions.items()}
    with old.MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    parser=old.inspect_prompt;old.inspect_prompt=inspect
    try:points,costs=old.audit_raw(run,v,reg,end,questions,len(questions)*12)
    finally:old.inspect_prompt=parser
    rows={}
    for link in read(checked(end['versions'][v]))['raw']:
        with closing(sqlite3.connect(checked(link).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            for i,m,a,s,raw,h in db.execute('select id,mode,arm,seed,raw,sha256 from cells'):
                assert h==points[i,m,a,s]['raw']==digest(raw);rows[i,m,a,s]=json.loads(raw)
    return points,costs,rows


def equivalence(versions,rows):
    stats=Counter();mismatches=[];v,w=versions
    for key,a in rows[v].items():
        b=rows[w][key];same_source=all(a[k]==b[k] for k in ('options','documents','statements','grant'))
        same_body=a['receipt'] is not None and b['receipt'] is not None and a['receipt']['body']==b['receipt']['body']
        same_prompt=a['prompt']==b['prompt'];sent_a=a['receipt'] is not None;sent_b=b['receipt'] is not None
        same_choice=bool(sent_a and sent_b and a['delivery']['response']['content']==b['delivery']['response']['content'])
        stats.update(n=1,source_and_controls=int(same_source),same_prompt=int(same_prompt),parent_sent=int(sent_a),
            same_body_when_parent_sent=int(same_body),same_choice_when_parent_sent=int(same_choice),
            rescued=int(not sent_a and sent_b),both_refused=int(not sent_a and not sent_b))
        if not same_source or sent_a and not (sent_b and same_body and same_prompt and same_choice):
            mismatches.append(key)
    return dict(counts=stats,mismatches=mismatches,pass_equivalence=not mismatches)


def boundaries(questions,gold,reg,rows):
    with ZipFile(checked(reg['candidates']['033'])) as z:
        mod={};exec(compile(z.read('src/eaief/context/choices.py'),'<sealed-033-renderer>','exec'),mod)
    ret=[];counts=Counter()
    for ident,g in gold.items():
        desired=g.get('free_legacy_compact')
        if desired is None:continue
        q=questions[ident];doc=dict(kind='value',known=1,root='snapshot/'+ident,scope=ident,unit='record',valid_from=1,valid_until=40,text=q['record'])
        record=[wire(doc).decode()]
        for seed,opts in enumerate(q['orders'],42):
            sizes={};key=ident,'free','D_full',seed;obs=rows['033'][key]
            for mode,expand,sectioned in [('normal',True,False),('json',False,False),('sectioned',True,True)]:
                for label,compact in [('full',False),('compact',True)]:
                    p=mod['choice_prompt'](q['question'],record,opts,compact=compact,expand=expand,sectioned=sectioned)
                    inspect('033',p,obs['documents'][0],q['question'],opts)
                    sizes[mode+'_'+label]=len(old.native_tokens(p))
            assert sizes['json_compact']==desired
            fits=min(sizes.values())+2<=1024;sent=bool(obs['receipt'])
            counts.update(n=1,feasible=int(fits),sent=int(sent),true_overflow=int(not fits),
                          misrouted=int(fits!=sent),legacy_exact=int(desired==1022))
            ret.append(dict(id=ident,seed=seed,sizes=sizes,observed_sent=sent))
    return dict(counts=counts,rows=ret,pass_admission=counts['misrouted']==0)


def verify(panel):
    assert panel in ('fresh','regression')
    run=BASE/('blind-native-'+panel);seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    design=read(checked(reg['design']));assert design['registered_at']<=reg['registered_at'] and checked(reg['worker_adapter']).is_file()
    questions={q['id']:q for q in read(checked(reg['public']))}
    versions=('031','033');runs={v:run for v in versions};data={};costs={};rows={}
    if panel=='regression':runs['031']=OUT.parent/'remediation-032/blind-native-fresh'
    for v in versions:data[v],costs[v],rows[v]=audit(runs[v],v,questions)
    if panel=='fresh':gold,released=old.reopen_gold(PANEL,KEY,AAD,reg,seal)
    else:
        src=OUT.parent/'remediation-032/blind';released=ref(src/'release.json');r=read(checked(released))
        assert r['commitment']==reg['commitment']==design['prior_panel']
        assert r['opened']['sha256']==read(checked(r['commitment']))['plaintext_sha256'];gold={i['id']:i for i in read(checked(r['opened']))['items']}
    assert set(gold)==set(questions)
    original=old.solve
    if panel=='fresh':old.solve=solve
    try:stats,comparisons,details=old.summarize(versions,questions,gold,data)
    finally:old.solve=original
    return immutable(BASE/f'review/blind-{panel}.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(old.__file__)),
        prompt_decoder=ref(Path(__file__).with_name('verify_system_retrieval_gate_033.py')),registration=end['registration'],
        candidates={v:read(checked(read(runs[v]/'end.json')['registration']))['candidates'][v] for v in versions},seals={v:ref(runs[v]/'end.json') for v in versions},
        oracle_release=released,design=reg['design'],results=stats,comparisons=comparisons,costs=costs,items=details,
        semantic_parent=equivalence(versions,rows),boundaries=boundaries(questions,gold,reg,rows)))


if __name__=='__main__':print(verify(sys.argv[1]))
